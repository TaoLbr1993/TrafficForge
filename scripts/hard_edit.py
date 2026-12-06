"""Build multi-step edits on small passenger-road subnetworks from frozen OSM maps."""
from collections import defaultdict, deque
from pathlib import Path
import random
import math
import shutil
import tempfile
import xml.etree.ElementTree as ET

from hard_real import ROOT, RELEASE, OLD, read

KINDS = ("shortcut", "closure", "capacity", "turn_control", "timed_transfer")


def edges_of(network):
    return {e.get("id"):e for e in network.findall("edge") if not e.get("function")}


def links_of(network, edges):
    return {(c.get("from"),c.get("to")) for c in network.findall("connection")
            if c.get("from") in edges and c.get("to") in edges}


def detour(first, last, avoid, successors, edges):
    start=edges[first].get("from")
    queue=deque([(first,[first],{start,edges[first].get("to")})])
    while queue:
        edge,path,nodes=queue.popleft()
        if edge==last:
            return path
        if len(path)>=9:
            continue
        for nxt in sorted(successors[edge]):
            end=edges[nxt].get("to")
            if nxt!=avoid and end not in nodes:
                queue.append((nxt,path+[nxt],nodes|{end}))
    return None


def select(source, kind, rng):
    graph=ET.parse(source).getroot()
    edges={}
    for edge_id,edge in edges_of(graph).items():
        lanes=edge.findall("lane")
        if not lanes or len({l.get("speed") for l in lanes})!=1:
            continue
        if any(("allow" in l.attrib and "passenger" not in l.get("allow").split() and "all" not in l.get("allow").split())
               or "passenger" in l.get("disallow","").split() or float(l.get("speed"))<=0 for l in lanes):
            continue
        edges[edge_id]=edge
    junctions={j.get("id"):j for j in graph.findall("junction")}
    succ=defaultdict(set); adjacent=defaultdict(set)
    for a,b in links_of(graph,edges):
        succ[a].add(b)
    direct=set()
    for eid,e in edges.items():
        a,b=e.get("from"),e.get("to")
        direct.add((a,b));adjacent[a].add(eid);adjacent[b].add(eid)
    ordered=sorted(edges);rng.shuffle(ordered)
    for a in ordered:
        for b in sorted(succ[a]):
            for c in sorted(succ[b]):
                main=[a,b,c]
                nodes=[edges[a].get("from")]+[edges[k].get("to") for k in main]
                if len(set(nodes))!=4 or (nodes[0],nodes[-1]) in direct:
                    continue
                alt=detour(a,c,b,succ,edges) if kind=="closure" else []
                if alt is None:
                    continue
                branch=next((z for z in sorted(succ[a]-{b}) if edges[z].get("to") not in nodes),None)
                if kind=="turn_control" and (not branch or junctions[nodes[1]].get("type")=="traffic_light"):
                    continue
                keep=set(main+alt)
                if branch:keep.add(branch)
                pending=deque(nodes)
                seen=set()
                while pending and len(keep)<24:
                    n=pending.popleft()
                    if n in seen:continue
                    seen.add(n)
                    for eid in sorted(adjacent[n]):
                        keep.add(eid);e=edges[eid]
                        pending.extend([e.get("from"),e.get("to")])
                back=[(u,v) for u in sorted(keep) for v in sorted(succ[u]&keep)
                      if u!=v and b not in (u,v) and u not in main and v not in main
                      and edges[u].get("from")!=edges[v].get("to")]
                if not back:continue
                return junctions,{k:edges[k] for k in sorted(keep)},main,alt,branch,list(rng.choice(back))
    raise ValueError("no eligible corridor")


def write_xml(path,root):
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)


def compile_net(tmp, dest, nodes, edges, signal, forbidden, convert):
    nod=ET.Element("nodes");edg=ET.Element("edges")
    for n,j in sorted(nodes.items()):
        typ="traffic_light" if n==signal else "priority"
        ET.SubElement(nod,"node",id=n,x=j.get("x"),y=j.get("y"),type=typ)
    for eid,attrs in sorted(edges.items()):
        ET.SubElement(edg,"edge",id=eid,**attrs)
    write_xml(tmp/"base.nod.xml",nod);write_xml(tmp/"base.edg.xml",edg)
    args=["--node-files",tmp/"base.nod.xml","--edge-files",tmp/"base.edg.xml",
          "--no-turnarounds","true","--output-file",dest]
    if forbidden:
        con=ET.Element("connections");ET.SubElement(con,"delete",**dict(zip(("from","to"),forbidden)))
        write_xml(tmp/"restrict.con.xml",con);args+=["--connection-files",tmp/"restrict.con.xml"]
    convert(args)


def routes(path,entries):
    root=ET.Element("routes")
    for i,(edges,start,end,rate) in enumerate(entries):
        ET.SubElement(root,"route",id=f"r{i}",edges=" ".join(edges))
    for i,(_,start,end,rate) in enumerate(entries):
        ET.SubElement(root,"flow",id=f"f{i}",route=f"r{i}",begin=str(start),end=str(end),vehsPerHour=str(rate))
    write_xml(path,root)


def check_routes(path,net,entries):
    external=edges_of(net);links=links_of(net,external);root=ET.parse(path).getroot()
    by_id={r.get("id"):r.get("edges").split() for r in root.findall("route")}
    actual=[]
    for f in root.findall("flow"):
        seq=by_id[f.get("route")]
        assert all(e in external for e in seq) and all(z in links for z in zip(seq,seq[1:]))
        actual.append((seq,int(f.get("begin")),int(f.get("end")),int(f.get("vehsPerHour"))))
    assert actual==entries


def instruction(i, text):
    selector = "每小时流率较高的车流" if i%4 in (0,3) else "原路线经过三段有向道路的车流"
    return (f"读取输入乘用车需求，把{selector}称为主线流，另一股称为背景流。"
            +text.replace("f0","主线流").replace("f1","背景流")
            +" 保留其余道路、限速、车道数和未要求变更的需求。需求记录可重命名，按行驶路线、时段和流率核验。")


def build_one(i,source,stage,convert,smoke):
    kind=KINDS[i%5];ident=f"hard-edit-{i:03d}"
    junctions,patch,main,alternative,branch,back=select(ROOT/source["artifacts"]["reference_net"],kind,random.Random(1101+i))
    start,middle,end=main
    attrs={eid:{"from":e.get("from"),"to":e.get("to"),"numLanes":str(len(e.findall("lane"))),
                "speed":e.find("lane").get("speed")} for eid,e in patch.items()}
    nodes={n:junctions[n] for e in attrs.values() for n in (e["from"],e["to"])}
    inputs=stage/"inputs"/ident;ref=stage/"references"/ident
    inputs.mkdir(parents=True);ref.mkdir(parents=True)
    before=inputs/"input.net.xml";after=ref/"reference.net.xml"
    rate=400+40*(i%9); bg=100+20*(i%7)
    baseflows=[(main,0,3600,rate),(back,0,3600,bg)]
    output=baseflows.copy()
    with tempfile.TemporaryDirectory() as directory:
        tmp=Path(directory)
        compile_net(tmp,before,nodes,attrs,None,None,convert)
        g0=ET.parse(before).getroot(); e0=edges_of(g0);l0=links_of(g0,e0)
        input_flows=baseflows[::-1] if i%2 else baseflows
        routes(inputs/"input.rou.xml",input_flows)
        check_routes(inputs/"input.rou.xml",g0,input_flows)
        smoke(before,inputs/"input.rou.xml")
        updates={k:dict(e) for k,e in attrs.items()};signal=forbidden=None
        target={}; touched=set()
        if kind=="shortcut":
            ab=attrs[start]["from"],attrs[end]["to"];link="relief_"+str(i)
            updates[link]={"from":ab[0],"to":ab[1],"numLanes":"1","speed":"12"}
            touched.update(ab); share=[20,25,40,50][(i//5)%4]
            moved=rate*share//100;output=[(main,0,3600,rate-moved),([link],0,3600,moved),baseflows[1]]
            text=f"为 f0 开一条从整条路线起点直达终点的单向联络路 {link}，1 车道，限速 12 米/秒。把 f0 每小时流量的 {share}% 分到新路上，余量仍走原路线。"
            target={"add":{link:updates[link]}}
        elif kind=="closure":
            touched.update([attrs[middle]["from"],attrs[middle]["to"]]);del updates[middle]
            output=[(alternative,0,3600,rate),baseflows[1]]
            text="因施工，删除 f0 路线的第二段有向道路，保留反方向已有道路。为 f0 重找一条无掉头、不重复节点的可行绕行路线，保持首末道路和原每小时流量。任一符合条件的绕行均可。"
            target={"delete":middle,"acceptable_routes":"any simple passenger path with original first/last roads"}
        elif kind=="capacity":
            lanes=int(attrs[middle]["numLanes"])+1; speed=round(float(attrs[end]["speed"])*0.75,2)
            updates[middle]["numLanes"]=str(lanes);updates[end]["speed"]=str(speed)
            touched.update([attrs[middle]["from"],attrs[middle]["to"]])
            text="将 f0 路线第二段沿行驶方向增加一条车道；紧接着的第三段限速降至原值的 75%（米/秒，允许 0.01 的舍入差）。两股车流保持原路线、时段和流率。"
            target={"lane_count":{middle:lanes},"speed_mps":{end:speed}}
        elif kind=="turn_control":
            signal=attrs[start]["to"];forbidden=(start,branch);touched.add(signal)
            assert forbidden in l0
            text=f"把 f0 第一次转入下一段道路的路口改成信号灯控制。仅禁止从 f0 第一段转入支路 {branch} 的直接转向。保留 f0、f1 原路线、流率和时段，以及路口的其他已有转向。"
            target={"signal":signal,"forbid_direct_turn":list(forbidden)}
        else:
            cut=[900,1200,1800][(i//5)%3];moved=rate//4
            output=[(main,0,cut,rate-moved),(back,0,cut,bg+moved),(main,cut,3600,rate),(back,cut,3600,bg)]
            text=f"道路保持原样。首 {cut//60} 分钟将 f0 原每小时流率的四分之一转配到 f1；两股车流仍各走自己的路线。随后至第 60 分钟恢复原分配。每个时段总流率都要与输入相同。"
        if kind=="timed_transfer":shutil.copyfile(before,after)
        else:compile_net(tmp,after,nodes,updates,signal,forbidden,convert)
    g1=ET.parse(after).getroot(); e1=edges_of(g1);l1=links_of(g1,e1)
    assert set(e1)==set(updates)
    for k,req in updates.items():
        e=e1[k];ll=e.findall("lane")
        assert (e.get("from"),e.get("to"),len(ll))==(req["from"],req["to"],int(req["numLanes"]))
        assert all(abs(float(l.get("speed"))-float(req["speed"]))<=0.011 for l in ll)
    def unchanged(links,edges):
        return {(a,b) for a,b in links if edges[a].get("to") not in touched}
    assert unchanged(l0,e0)==unchanged(l1,e1)
    if forbidden:
        assert l1==l0-{forbidden} and any(j.get("id")==signal and j.get("type")=="traffic_light" for j in g1.findall("junction"))
    if kind=="closure":
        seq=[e1[alternative[0]].get("from")]+[e1[k].get("to") for k in alternative]
        assert len(seq)==len(set(seq)) and middle not in alternative
    routes(ref/"demand.rou.xml",output);check_routes(ref/"demand.rou.xml",g1,output)
    for time in (0,900,1200,1800,3599):
        assert sum(r for _,s,e,r in output if s<=time<e)==rate+bg
    smoke(after,ref/"demand.rou.xml")
    case={"id":ident,"task":"edit","instruction":instruction(i,text),
          "inputs":{"input_net":f"{RELEASE}/inputs/{ident}/input.net.xml","input_routes":f"{RELEASE}/inputs/{ident}/input.rou.xml"}}
    expected={**target,"preserve_unspecified":True,"demand":[{"from_edge":p[0],"to_edge":p[-1],"begin_s":a,"end_s":b,"vehicles_per_hour":r,
              **({} if kind=="closure" and idx==0 else {"path":p})} for idx,(p,a,b,r) in enumerate(output)]}
    return case,{**case,"expected":expected,"category":kind,"source_case":source["id"],"source_group":Path(source["artifacts"]["source_metadata"]).parent.name,
                 "patch_edge_ids":sorted(patch),"artifacts":{**case["inputs"],"reference_net":f"{RELEASE}/references/{ident}/reference.net.xml",
                 "reference_routes":f"{RELEASE}/references/{ident}/demand.rou.xml"}}
