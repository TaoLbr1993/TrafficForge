"""Materialize one SFT target (or supplied final JSON) into SUMO network and route XML."""
import argparse
import json
import math
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET
from build_support import HERE, adapter, load_rows

def candidates(row):
    text=row["messages"][1]["content"]
    return json.loads(text.split("公开 OSM 查询结果（题面顺序）：\n")[1].split("\n")[0])

def geo_plan(row,plan,folder):
    if "center_node" in plan:
        chosen=next(r for r in candidates(row) if str(r["osm_node"])==str(plan["center_node"]))
        lat,lon=chosen["lat"],chosen["lon"]
    else:
        lat,lon=map(float,plan["center"])
    size=float(plan["size_m"])
    kind=plan["shape"]
    if kind=="circle":
        delta=[(size*math.cos(a*math.tau/36),size*math.sin(a*math.tau/36)) for a in range(36)]
    elif kind=="rectangle":
        h=size/2
        delta=[(-h,-h),(h,-h),(h,h),(-h,h)]
    else:
        raise ValueError("unknown shape")
    polygon=",".join(f"{v:.8f}" for x,y in delta for v in
                     (lon+x/(111320*math.cos(math.radians(lat))),lat+y/111320))
    net=folder/"model.net.xml"
    source=HERE/"sources"/(row["source"]+".osm.xml.gz")
    adapter.binary("netconvert","--osm-files",source,"--keep-edges.by-vclass","passenger",
                   "--keep-edges.in-geo-boundary",polygon,"--output-file",net)
    routed=folder/"model.rou.xml"
    has_flow=adapter.build_flows(plan,net,routed,{"task":"real_map"})
    adapter.binary("sumo","-n",net,"--end","1","--route-steps","0","--no-step-log","true",
                   *(["-r",routed] if has_flow else []))
    if has_flow:
        endpoints,_=adapter.flow_graph(net)
        xml=ET.parse(routed).getroot()
        routes={r.get("id"):r.get("edges").split() for r in xml.findall("route")}
        actual=xml.findall("flow")
        assert len(actual)==len(plan["flows"])
        for demand,rendered in zip(plan["flows"],actual):
            path=routes[rendered.get("route")]
            expected=[demand[k] for k in ("from_node","via_node","to_node")]
            assert len(path)==2 and [endpoints[path[0]][0],endpoints[path[0]][1],endpoints[path[1]][1]]==expected
            assert tuple(float(rendered.get(k)) for k in ("begin","end","vehsPerHour"))==tuple(demand[k] for k in ("begin","end","rate"))
    return {"net":net.name,"routes":routed.name if has_flow else None}

def render(row,plan,folder):
    folder.mkdir(parents=True,exist_ok=True)
    if row["task"]=="real_map":
        return geo_plan(row,plan,folder)
    case={"task":row["task"]}
    if row["task"]=="edit":
        case["inputs"]={}
        with ZipFile(HERE/"edit_inputs.zip") as z:
            for key,name in (("input_net","input.net.xml"),("input_routes","input.rou.xml")):
                dest=folder/name
                dest.write_bytes(z.read(row["id"]+"/"+name))
                case["inputs"][key]=str(dest.resolve())
    result=adapter.materialize(case,plan,folder)
    if result.get("flow_execution")=="rejected":
        raise ValueError(result["flow_error"])
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("id")
    parser.add_argument("output",type=Path)
    parser.add_argument("--plan",type=Path)
    args=parser.parse_args()
    row=next(r for r in load_rows(HERE/"train.jsonl") if r["id"]==args.id)
    plan=json.loads(args.plan.read_text(encoding="utf8") if args.plan else row["messages"][2]["content"])
    print(render(row,plan,args.output))
