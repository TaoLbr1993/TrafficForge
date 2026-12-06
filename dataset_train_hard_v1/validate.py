"""Audit release cardinality, held-out overlap and answer consistency from public input."""
from collections import Counter, defaultdict
import hashlib
import json
import math
import re
import subprocess
from zipfile import ZipFile
import xml.etree.ElementTree as ET
from build_support import CACHE, HERE, ROOT, adapter, dump, load_rows
from replay import candidates

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def spherical(p,q):
    y,x,u,v=map(math.radians,(*p,*q))
    a=math.sin((u-y)/2)**2+math.cos(y)*math.cos(u)*math.sin((v-x)/2)**2
    return 2*6371000*math.atan2(math.sqrt(a),math.sqrt(1-a))

def score_real(row,prompt,plan):
    rows=candidates(row)
    names=prompt.split("查询以下备选地点的位置：")[1].split("。")[0].split("；")
    assert names==[r["place"] for r in rows] and 3<=len(set(names))==len(rows)<=4
    pts=[(float(y),float(x)) for y,x in re.findall(r"（([\d.-]+), ([\d.-]+)）",prompt)]
    assert pts and len(set(r["osm_node"] for r in rows))==len(rows)
    a=pts[0]
    kind=row["subtype"]
    eligible=list(rows)
    if kind=="direction":
        sign=1 if "正北" in prompt else -1
        eligible=[r for r in rows if (r["lat"]-a[0])*sign>0]
        assert 2<=len(eligible)<len(rows)
    def metric(r):
        p=(r["lat"],r["lon"])
        if kind=="minimax":
            return max(spherical(p,a),spherical(p,pts[1]))
        if kind=="midpoint":
            return spherical(p,[(x+y)/2 for x,y in zip(*pts)])
        return spherical(p,a)
    rank=sorted(eligible,key=metric)
    target=rank[int(kind=="backup")]
    margin=min(abs(metric(target)-metric(r)) for r in rank if r is not target)
    assert target["osm_node"]==plan["center_node"] and margin>=15
    shape,unit=re.search(r"(直径|周长) ([\d.]+) 公里",prompt).groups()
    assert plan["shape"]==("circle" if shape=="直径" else "rectangle")
    assert abs(float(unit)*1000/(2 if shape=="直径" else 4)-plan["size_m"])<1e-6
    assert 1000<=plan["size_m"]<=3000
    if plan["flows"]:
        m=re.search(r"从 OSM 节点 (\d+) 经相邻节点 (\d+) 直接驶向 (\d+)。首 (\d+) 分钟每小时 (\d+) 辆",prompt)
        a,b,c,mins,q=m.groups()
        assert not {a,b,c}.intersection(r["osm_node"] for r in rows)
        assert len({a,b,c})==3
        assert [(f["from_node"],f["via_node"],f["to_node"],f["begin"],f["end"],f["rate"]) for f in plan["flows"]]==[(a,b,c,0,int(mins)*60,int(q)),(a,b,c,int(mins)*60,3600,2*int(q))]
    else:
        assert "车流从 OSM" not in prompt
    return rows

def score_edit(row,z,plan):
    msg=row["messages"][1]["content"]
    g=json.loads(msg.split("题面指定的输入数据：\n")[1])
    net=ET.fromstring(z.read(row["id"]+"/input.net.xml"))
    rou=z.read(row["id"]+"/input.rou.xml").decode()
    assert rou.splitlines()==g["input_routes_xml"].splitlines()
    edges={e.get("id"):[e.get("from"),e.get("to"),len(e.findall("lane")),float(e.find("lane").get("speed"))] for e in net.findall("edge") if not e.get("function")}
    assert edges==g["edges_id_to_from_to_lanes_speed"]
    turns=sorted({(c.get("from"),c.get("to")) for c in net.findall("connection") if c.get("from") in edges and c.get("to") in edges})
    assert turns==list(map(tuple,g["turns_from_to"]))
    graph_nodes={j.get("id"):j.get("type") for j in net.findall("junction") if j.get("type")!="internal"}
    assert graph_nodes==g["nodes"]
    xml=ET.fromstring(rou)
    paths={r.get("id"):r.get("edges").split() for r in xml.findall("route")}
    fs=sorted(xml.findall("flow"),key=lambda f:float(f.get("vehsPerHour")),reverse=True)
    main,bg=(paths[f.get("route")] for f in fs)
    rate,back=(int(f.get("vehsPerHour")) for f in fs)
    assert len(main)==3 and len(bg)==2
    kind=row["subtype"]
    first,mid,last=main
    if kind=="shortcut":
        add,=plan["add_edges"]
        assert [add["from"],add["to"]]==[edges[first][0],edges[last][1]] and add["id"] not in edges
        assert re.search(rf'{add["id"]}，{add["lanes"]} 车道、限速 {add["speed"]} 米',msg)
    if kind=="closure":
        assert plan["remove_edges"]==[mid]
        path=plan["flows"][0]["edges"]
        nodes=[edges[path[0]][0]]+[edges[e][1] for e in path]
        assert (path[0],path[-1])==(first,last) and len(set(nodes))==len(nodes) and mid not in path
    if kind=="capacity":
        inc,factor=map(int,re.search(r"增加 (\d+) 条车道，第三段的限速调至原值的 (\d+)%",msg).groups())
        assert plan["set_edges"]==[dict(id=mid,lanes=edges[mid][2]+inc),dict(id=last,speed=round(edges[last][3]*factor/100,2))]
    if kind=="turn_control":
        assert plan["node_types"]==[dict(id=edges[first][1],type="traffic_light")]
        t,=plan["disable_turns"]
        assert t["from"]==first and (first,t["to"]) in turns and t["to"]!=mid and t["to"] in msg
    if "flows" in plan:
        assert plan["replace_flows"] is True
        for tt in sorted({0,3599}|{f["begin"] for f in plan["flows"]}):
            assert sum(f["rate"] for f in plan["flows"] if f["begin"]<=tt<f["end"])==rate+back
        if kind in ("timed_transfer","shortcut"):
            pct=int(re.search(r"的 (\d+)%",msg)[1])
            assert plan["flows"][0]["rate"]==rate-rate*pct//100
    else:
        assert kind in ("capacity","turn_control")
    return edges

def geometry(nodes,edges):
    left=min(x for x,y,t in nodes.values())
    low=min(y for x,y,t in nodes.values())
    def point(key):
        x,y,t=nodes[key]
        return (round(x-left,3)+0.0,round(y-low,3)+0.0,t)
    return tuple(sorted((point(a),point(b),int(lanes),float(speed)) for a,b,lanes,speed in edges))

def audit(complete=True):
    train=load_rows(HERE/"train.jsonl")
    public=load_rows(ROOT/"dataset_hard_v1/public.jsonl")
    ref=load_rows(ROOT/"dataset_hard_v1/references.jsonl")
    assert len(train)==len({r["id"] for r in train})==6000 and len(public)==300
    assert {r["split"] for r in train}=={"train"}
    tasks=Counter(r["task"] for r in train)
    assert tasks==dict(synthetic=2000,edit=2000,real_map=2000)
    test_ids={r["id"] for r in public}
    test_asks={r["instruction"].strip() for r in public}
    test_centers={str(r["expected"].get("osm_id") or r["expected"]["osm_intersection_node_id"]) for r in ref if r["task"]=="real_map"}
    test_edges={e for r in ref if r["task"]=="edit" for e in r["patch_edge_ids"]}
    test_lookup={r["osm_node"] for p in (ROOT/"dataset_hard_v1/lookup").glob("*.jsonl") for r in load_rows(p)}
    test_geometry=set()
    for r in ref:
        if r["task"]=="synthetic":
            paths=r["artifacts"]
            ns={n.get("id"):(float(n.get("x")),float(n.get("y")),n.get("type","priority")) for n in ET.parse(ROOT/paths["nodes"]).getroot().findall("node")}
            es=[(e.get("from"),e.get("to"),e.get("numLanes"),e.get("speed")) for e in ET.parse(ROOT/paths["edges"]).getroot().findall("edge")]
            test_geometry.add(geometry(ns,es))
    queries=set(); prompts=set(); centers=Counter(); all_cand=set(); edges=set()
    counts=defaultdict(Counter); cities=defaultdict(Counter); shapes=Counter(); sizes=set(); traffic=Counter()
    patches=set(); grades=Counter(); train_geometries=set()
    with ZipFile(HERE/"edit_inputs.zip") as z:
        assert len(z.namelist())==len(set(z.namelist()))==4000 and z.testzip() is None
        for r in train:
            task=r["task"];counts[task][r["subtype"]]+=1
            assert r["id"] not in test_ids
            msg=r["messages"]
            assert [m["role"] for m in msg]==["system","user","assistant"]
            prompt=msg[1]["content"].split("\n\n")[0].strip()
            assert msg[1]["content"] not in prompts and prompt not in test_asks
            queries.add(prompt);prompts.add(msg[1]["content"])
            plan=json.loads(msg[2]["content"])
            if task!="synthetic":
                cities[task][r["source"]]+=1
            if task=="real_map":
                all_cand.update(x["osm_node"] for x in score_real(r,prompt,plan))
                centers[plan["center_node"]]+=1; shapes[plan["shape"]]+=1;sizes.add(plan["size_m"])
                traffic[task]+=bool(plan["flows"])
            elif task=="edit":
                edges.update(score_edit(r,z,plan));patches.add(r["patch_sha256"])
            else:
                traffic[task]+=bool(plan["flows"])
                es=plan["edges"];ns={n["id"]:(n["x"],n["y"],n["type"]) for n in plan["nodes"]}
                assert len(ns)==len(plan["nodes"]) and len(es)==len({e["id"] for e in es})
                assert all(e["from"] in ns and e["to"] in ns and e["lanes"]>0 and e["speed"]>0 for e in es)
                train_geometries.add(geometry(ns,[(e["from"],e["to"],e["lanes"],e["speed"]) for e in es]))
                if plan["flows"]:
                    assert all(f["from"] in prompt and f["to"] in prompt and str(f["rate"]) in prompt for f in plan["flows"])
    assert len(prompts)==6000 and not(test_centers&centers.keys() or test_lookup&all_cand or edges&test_edges)
    assert not train_geometries.intersection(test_geometry)
    checks={}
    for path in [*CACHE.glob("*.real.jsonl"),HERE/"train.jsonl"]:
        verified=CACHE/(path.stem+"."+digest(path)[:10]+".checks.jsonl")
        if verified.exists():
            checks.update({r["id"]:r["passed"] for r in load_rows(verified)})
    if not complete:
        print("Structural audit passed",dict(tasks),dict(shapes),dict(traffic),len(centers),len(patches),len(train_geometries),len(queries),len(all_cand))
        return
    assert set(checks)=={r["id"] for r in train if r["task"]=="real_map"} and all(checks.values())
    report=dict(rows=len(train),tasks=tasks,subtypes=counts,cities=cities,unique_public_messages=len(prompts),
        distinct_instructions_without_input=len(queries),unique_real_centers=len(centers),
        maximum_queries_at_one_center=max(centers.values()),distinct_candidate_nodes=len(all_cand),
        shapes=shapes,sizes_m=sorted(sizes),with_requested_traffic=traffic,unique_edit_patch_edge_sets=len(patches),
        distinct_synthetic_geometries_ignoring_edge_names=len(train_geometries),
        test_rows=len(public),shared_synthetic_configurations_with_test=0,shared_ids=0,shared_instructions_with_test=0,shared_center_osm_ids=0,
        train_candidate_ids_in_test_gazetteers=0,shared_edit_edge_ids_with_test=0,
        sumo_network_and_route_loading=dict(synthetic=2000,real_map=len(checks),edit=2000),
        sumo_version=subprocess.check_output([str(adapter.BIN/"sumo"),"--version"],text=True).splitlines()[0],
        sha256={p.name:digest(p) for p in (HERE/"train.jsonl",HERE/"edit_inputs.zip",ROOT/"dataset_hard_v1/public.jsonl")})
    (HERE/"validation.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False))

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--structural-only",action="store_true")
    audit(not parser.parse_args().structural_only)
