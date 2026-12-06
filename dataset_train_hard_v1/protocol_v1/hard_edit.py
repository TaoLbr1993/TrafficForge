"""Pinned TrafficForge hard-v1 routines from scripts/hard_edit.py."""

from collections import deque
import xml.etree.ElementTree as ET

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
