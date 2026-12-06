"""Generate directed road-edit problems on passenger-road patches from the training cities."""
from collections import deque
import hashlib
import random
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET
from build_support import adapter, dump, flow, hard_edit, record

def select(city,kind,rng):
    for attempt in range(1200):
        first=rng.choice(city.ordered)
        if not city.succ[first]:
            continue
        second=rng.choice(sorted(city.succ[first]))
        if not city.succ[second]:
            continue
        third=rng.choice(sorted(city.succ[second]))
        main=[first,second,third]
        nodes=[city.ends[first][0]]+[city.ends[e][1] for e in main]
        if len(set(nodes))!=4 or any(city.ends[e]==(nodes[0],nodes[-1]) for e in city.adj[nodes[0]]):
            continue
        alt=hard_edit.detour(first,third,second,city.succ,city.edges) if kind=="closure" else []
        if alt is None:
            continue
        branches=sorted(e for e in city.succ[first] if city.ends[e][1] not in nodes)
        if kind=="turn_control" and not branches:
            continue
        branch=rng.choice(branches) if branches else None
        keep=set(main+alt)
        if branch:
            keep.add(branch)
        todo=deque(nodes)
        visited=set()
        while todo and len(keep)<20:
            n=todo.popleft()
            if n in visited:
                continue
            visited.add(n)
            for e in sorted(city.adj[n]):
                keep.add(e)
                todo.extend(city.ends[e])
        others=[(a,b) for a in sorted(keep-set(main)) for b in sorted((city.succ[a]&keep)-set(main))
                if city.ends[a][0]!=city.ends[b][1]]
        if others:
            return sorted(keep),main,alt,branch,list(rng.choice(others))
    raise ValueError("no viable road patch: "+city.name+" "+kind)

def verify_flows(path,tree,expected):
    links=hard_edit.links_of(tree,hard_edit.edges_of(tree))
    doc=ET.parse(path).getroot()
    paths={r.get("id"):r.get("edges").split() for r in doc.findall("route")}
    actual=[]
    for f in doc.findall("flow"):
        seq=paths[f.get("route")]
        assert all(p in links for p in zip(seq,seq[1:]))
        actual.append((seq,float(f.get("begin")),float(f.get("end")),float(f.get("vehsPerHour"))))
    assert actual==expected

def edit(i,city):
    rng=random.Random(840001+i)
    kind=hard_edit.KINDS[i%5]
    for _ in range(100):
        keep,main,alt,branch,back=select(city,kind,rng)
        attrs={e:{"from":city.ends[e][0],"to":city.ends[e][1],"numLanes":str(len(city.edges[e].findall("lane"))),
                  "speed":city.edges[e].find("lane").get("speed")} for e in keep}
        nodes={n:city.junctions[n] for e in keep for n in city.ends[e]}
        start,mid,end=main
        rate=rng.randrange(5,18)*100
        bg=rng.randrange(2,9)*25
        original=[(main,0,3600,rate),(back,0,3600,bg)]
        after=original.copy()
        newroad="relief_"+str(rng.randrange(1000,99999))
        factor=rng.choice([60,70,75,80,90])
        share=rng.choice([15,20,25,30,40,50])
        moved=rate*share//100
        if kind=="shortcut":
            lanes=rng.choice([1,2])
            speed=rng.choice([10,11,12,14,16])
            plan={"add_edges":[dict(id=newroad,**{"from":attrs[start]["from"],"to":attrs[end]["to"]},lanes=lanes,speed=speed)]}
            ask=f"从主线整条路线起点到终点增建单向道路 {newroad}，{lanes} 车道、限速 {speed} 米/秒。将主线流率的 {share}% 转入新路，其余仍走原路。"
            after=[(main,0,3600,rate-moved),([newroad],0,3600,moved),original[1]]
        elif kind=="closure":
            plan={"remove_edges":[mid]}
            ask="施工期间删除主线第二段有向道路，保留已有反向道路。主线须保留原首末道路，选择不掉头且不重复节点的绕行路线；流率和时段保持原值。"
            after=[(alt,0,3600,rate),original[1]]
        elif kind=="capacity":
            inc=rng.choice([1,2])
            plan={"set_edges":[{"id":mid,"lanes":int(attrs[mid]["numLanes"])+inc},
                               {"id":end,"speed":round(float(attrs[end]["speed"])*factor/100,2)}]}
            ask=f"将主线第二段沿行驶方向增加 {inc} 条车道，第三段的限速调至原值的 {factor}%（米/秒，保留两位小数）。"
        elif kind=="turn_control":
            plan={"node_types":[{"id":attrs[start]["to"],"type":"traffic_light"}],"disable_turns":[{"from":start,"to":branch}]}
            ask=f"主线第一次转向的路口改用信号灯。仅禁止从主线第一段直接转入支路 {branch} 的转向，其他允许的转向都要保留。"
        else:
            plan={}
            cut=rng.choice([600,900,1200,1500,1800])
            ask=f"在首 {cut//60} 分钟把主线原流率的 {share}% 转配给背景流，之后至第 60 分钟恢复。每个时段总流率保持不变。"
            after=[(main,0,cut,rate-moved),(back,0,cut,bg+moved),(main,cut,3600,rate),(back,cut,3600,bg)]
        if after!=original:
            plan.update(replace_flows=True,flows=[flow(p,r,b,e) for p,b,e,r in after])
        descr=["流率较高","输入路线包含三段有向道路"][i//5%2]
        ask=f"读取输入路网和乘用车需求。把{descr}的车流称为主线，另一股称为背景流。"+ask+" 未指定的道路、转向和需求保持原样。"
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            base=folder/"input.net.xml"
            routes=folder/"input.rou.xml"
            try:
                hard_edit.compile_net(folder,base,nodes,attrs,None,None,lambda args:adapter.binary("netconvert",*args))
                hard_edit.routes(routes,original)
                tree=ET.parse(base).getroot()
                hard_edit.check_routes(routes,tree,original)
                inputs={"input_net":str(base),"input_routes":str(routes)}
                case={"task":"edit","inputs":inputs,"instruction":ask}
                msg=adapter.model_messages(case)
                result=adapter.materialize(case,plan,folder)
                if result.get("flow_execution")!="loaded":
                    raise ValueError(str(result))
                after_tree=ET.parse(folder/result["net"]).getroot()
                verify_flows(folder/result["routes"],after_tree,after)
                if kind=="turn_control":
                    before_turns=hard_edit.links_of(tree,hard_edit.edges_of(tree))
                    after_turns=hard_edit.links_of(after_tree,hard_edit.edges_of(after_tree))
                    assert after_turns==before_turns-{(start,branch)}
            except (AssertionError,ValueError):
                continue
            msg.append({"role":"assistant","content":dump(plan)})
            row=record("edit",i,kind,msg,source=city.name,
                       patch_sha256=hashlib.sha256(dump(sorted(keep)).encode()).hexdigest())
            # Dropping SUMO generation comments removes temporary machine paths and timestamps.
            return row,ET.tostring(tree,encoding="utf-8",xml_declaration=True),routes.read_bytes()
    raise ValueError(f"Could not realize edit {i} ({city.name}/{kind})")
