"""Convert model-supplied plans and local OSM inputs into SUMO artifacts."""
import collections
import functools
import json
import math
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import os
BIN = Path(os.environ.get("TRAFFICFORGE_SUMO_BIN", ROOT / (".deps/sumo/bin" if os.name == "nt" else ".deps/venv/bin")))
SOURCES = ROOT / "data_1_3km/artifacts"

SYSTEM = """你为 TrafficForge 执行 SUMO 路网任务。根据题面返回一个完整 JSON 对象，不要返回代码、Markdown 或解释。
坐标单位为米，x 向东、y 向北，方向角从正东逆时针计算。speed 单位米/秒；每条 edge 为一条有向道路。
车流的 rate 是辆/小时，begin 和 end 是相对于仿真起点的秒数。字段无内容时使用空数组或省略。
不要发明题目未要求的交通流，不要把一小时写成 60 秒。如果指定了道路 ID，图中应使用这些 ID 并保证对应车流方向可行驶。
"""

FLOW = 'flows 是数组，每项为 {"from":"起始道路ID","to":"终止道路ID","rate":150,"begin":0,"end":3600}。'
FORMATS = {
    "synthetic": """输出字段：
nodes: [{"id":"节点ID","x":0,"y":0,"type":"priority"}]。信号灯用 traffic_light。
edges: [{"id":"道路ID","from":"节点ID","to":"节点ID","lanes":1,"speed":13}]。双向道路要分别定义。
roundabout: 环岛环道按通行顺序的 edge ID 数组，仅环岛需要。"""+ FLOW,
    "edit": """输出字段：
add_edges: [{"id":"新道路ID","from":"节点ID","to":"节点ID","lanes":1,"speed":13}]。
remove_edges: 要删除的道路 ID 字符串数组。
set_edges: [{"id":"道路ID","lanes":2}] 或 [{"id":"道路ID","speed":13}]，仅写要改的属性。
node_types: [{"id":"节点ID","type":"traffic_light"}]，控制类型为 traffic_light 或 priority。
disable_turns: [{"from":"驶入道路ID","to":"驶出道路ID"}]。
只给出要求的变更，不重复未改动的节点、道路或连接。"""+ FLOW,
    "real_map": """输出 shape（circle 或 rectangle）和 size_m（圆半径或正方形边长，米）。
用一个方法指定中心：题面给出坐标时输出 center:[纬度,经度]；题面标明中心的 OSM 节点 ID 时输出 center_node:"ID"；交叉口提供 city 和 intersection:["路名1","路名2"]；若题目描述路名1靠近路名2，提供 city 和 nearby:["路名1","路名2"]。路名请保留原文，由本地 OSM 快照查找。
city 可为 Berlin、Paris、New York、Tokyo、Amsterdam、Vienna。题面若指定纬经度可省略 city。
flows 为数组，每项为 {"from_node":"起点OSM节点ID","via_node":"路口OSM节点ID","to_node":"终点OSM节点ID","rate":150,"begin":0,"end":3600}。中心与车流途经路口可能不同。"""
}


@functools.lru_cache(maxsize=6)
def gazetteer(path):
    return {row["place"]:row for line in path.read_text(encoding="utf8").splitlines() if line and (row := json.loads(line))}


def model_messages(case):
    user = case["instruction"] + "\n\n" + FORMATS[case["task"]]
    if case["task"] == "real_map":
        index = gazetteer(ROOT / case["inputs"]["lookup_catalog"])
        names = case["instruction"].split("查询以下备选地点的位置：", 1)[1].split("。", 1)[0].split("；")
        if not 3 <= len(names) <= 4 or len(set(names)) != len(names):
            raise ValueError("Invalid candidate list in public instruction")
        user += "\n公开 OSM 查询结果（题面顺序）：\n" + json.dumps([index[n] for n in names], ensure_ascii=False)
        user += "\n请根据题意选址，返回所选候选的 center_node 或 center。"
    if case["task"] == "edit":
        user += "\nflows 可以指定完整行驶序列 edges:[道路ID,...] 代替 from/to。需要改变已有流量（含拆分、改道或分时）时，设置 replace_flows:true 并给出修改后的全部车流，含背景流。未改动需求时可省略 flows 和 replace_flows。"
        inputs = case["inputs"]
        root = ET.parse(ROOT / inputs["input_net"]).getroot()
        edges = {
            e.attrib["id"]: [e.attrib["from"], e.attrib["to"], len(e.findall("lane")),
                             float(e.find("lane").attrib["speed"])]
            for e in root.findall("edge") if not e.get("function")
        }
        graph = {
            "nodes": {n.attrib["id"]: n.get("type") for n in root.findall("junction")
                      if n.get("type") != "internal"},
            "edges_id_to_from_to_lanes_speed": edges,
            "turns_from_to": sorted({(c.attrib["from"], c.attrib["to"])
                                     for c in root.findall("connection")
                                     if c.get("from") in edges and c.get("to") in edges}),
        }
        if "input_routes" in inputs:
            graph["input_routes_xml"] = (ROOT / inputs["input_routes"]).read_text(encoding="utf8")
        user += "\n\n题面指定的输入数据：\n" + json.dumps(graph, ensure_ascii=False, separators=(",", ":"))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def binary(command, *args):
    result = subprocess.run([str(BIN / command), *map(str, args)], text=True,
                            capture_output=True, timeout=90)
    if result.returncode:
        raise ValueError((result.stderr or result.stdout or command).strip()[-1800:])


def write_xml(path, root):
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def add_edges(root, entries):
    for e in entries:
        ET.SubElement(root, "edge", id=str(e["id"]),
                      **{"from": str(e["from"]), "to": str(e["to"]),
                         "numLanes": str(e["lanes"]), "speed": str(e["speed"])})


def build_synthetic(plan, folder, net):
    nodes, edges = ET.Element("nodes"), ET.Element("edges")
    for n in plan["nodes"]:
        ET.SubElement(nodes, "node", id=str(n["id"]), x=str(n["x"]),
                      y=str(n["y"]), type=str(n.get("type", "priority")))
    add_edges(edges, plan["edges"])
    if plan.get("roundabout"):
        ET.SubElement(edges, "roundabout", edges=" ".join(plan["roundabout"]))
    nod, edg = folder / "model.nod.xml", folder / "model.edg.xml"
    write_xml(nod, nodes)
    write_xml(edg, edges)
    binary("netconvert", "--node-files", nod, "--edge-files", edg, "--output-file", net)


def build_edit(plan, folder, net, inputs):
    before = ROOT / inputs["input_net"]
    if not any(plan.get(k) for k in ("add_edges","remove_edges","set_edges","node_types","disable_turns")):
        shutil.copyfile(before, net)
        return
    # Hard-v1 edit inputs use straight roads, uniform lane properties and automatically
    # compiled turns. Recompile this representation rather than retaining stale lane links.
    root = ET.parse(before).getroot()
    nodes = ET.Element("nodes")
    controls = {}
    for n in root.findall("junction"):
        if n.get("id").startswith(":"):
            continue
        typ = n.get("type")
        controls[n.get("id")] = ET.SubElement(nodes, "node", id=n.get("id"), x=n.get("x"), y=n.get("y"),
                                              type="priority" if typ=="dead_end" else typ)
    for n in plan.get("node_types", []):
        if n["type"] not in ("traffic_light","priority"):
            raise ValueError("invalid junction control")
        controls[str(n["id"])].set("type", n["type"])
    edges = ET.Element("edges")
    by_id = {}
    for e in root.findall("edge"):
        if e.get("function"):
            continue
        lanes = e.findall("lane")
        by_id[e.get("id")] = ET.SubElement(edges, "edge", id=e.get("id"), **{
            "from":e.get("from"), "to":e.get("to"), "numLanes":str(len(lanes)), "speed":lanes[0].get("speed")})
    for e in plan.get("set_edges", []):
        edge = by_id[str(e["id"])]
        for key, attr in (("speed","speed"),("lanes","numLanes")):
            if key in e:
                edge.set(attr,str(e[key]))
    for eid in plan.get("remove_edges", []):
        edges.remove(by_id.pop(str(eid)))
    add_edges(edges, plan.get("add_edges", []))
    node_path, edge_path = folder/"changes.nod.xml", folder/"changes.edg.xml"
    write_xml(node_path, nodes)
    write_xml(edge_path, edges)
    args = ["--node-files",node_path,"--edge-files",edge_path,"--no-turnarounds","true"]
    turns = plan.get("disable_turns", [])
    if turns:
        conn = ET.Element("connections")
        for turn in turns:
            ET.SubElement(conn, "delete", **{"from":str(turn["from"]),"to":str(turn["to"])})
        con_path = folder/"changes.con.xml"
        write_xml(con_path,conn)
        args.extend(["--connection-files",con_path])
    binary("netconvert",*args,"--output-file",net)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


@functools.lru_cache(maxsize=1)
def sources():
    result = {}
    for folder in sorted(SOURCES.glob("*-place-*")):
        metadata = json.loads((folder / "source.json").read_text(encoding="utf8"))
        city = normalize(metadata["query"].split(",")[0])
        bounds = json.loads((folder / "download.json").read_text(encoding="utf8"))["bbox_wgs84"]
        result[city] = (folder / "source.osm.xml", bounds)
    return result


@functools.lru_cache(maxsize=6)
def osm_index(path):
    nodes = {}
    names = collections.defaultdict(set)
    for _, element in ET.iterparse(path):
        if element.tag == "node":
            nodes[element.attrib["id"]] = (float(element.attrib["lat"]), float(element.attrib["lon"]))
        elif element.tag == "way":
            refs = {n.attrib["ref"] for n in element.findall("nd")}
            for tag in element.findall("tag"):
                key = tag.attrib["k"]
                if key in {"name", "official_name", "alt_name", "name:en"}:
                    names[normalize(tag.attrib["v"])].update(refs)
        else:
            continue
        element.clear()
    return nodes, names


def locate(plan):
    snapshots = sources()
    city = normalize(str(plan.get("city", ""))).split(",")[0].strip()
    choices = [snapshots[city]] if city in snapshots else list(snapshots.values())
    if plan.get("center") is not None:
        lat, lon = map(float, plan["center"])
        for path, (west, south, east, north) in choices:
            if south <= lat <= north and west <= lon <= east:
                return (lat, lon), path
        raise ValueError("Model coordinates are outside the matching frozen OSM areas")
    matches = []
    for path, _ in choices:
        nodes, names = osm_index(path)
        if plan.get("center_node") is not None:
            key = str(plan["center_node"])
            if key in nodes:
                matches.append((nodes[key], path))
        elif plan.get("intersection"):
            first, second = map(normalize, plan["intersection"])
            matches.extend((nodes[key], path)
                           for key in names[first] & names[second] if key in nodes)
        elif plan.get("nearby"):
            first, second = map(normalize, plan["nearby"])
            left, right = sorted(names[first] & nodes.keys()), sorted(names[second] & nodes.keys())
            if left and right:
                def distance(pair):
                    (a, b), (c, d) = (nodes[key] for key in pair)
                    return (a - c) ** 2 + ((b - d) * math.cos(math.radians(a))) ** 2

                key, _ = min(((a, b) for a in left for b in right), key=distance)
                matches.append((nodes[key], path))
    if len(matches) != 1:
        raise ValueError(f"OSM center lookup returned {len(matches)} matching nodes")
    return matches[0]


def build_real(plan, folder, net):
    (lat, lon), source = locate(plan)
    kind = plan["shape"]
    size = float(plan["size_m"])
    if not 0 < size <= 10000 or kind not in {"circle", "rectangle"}:
        raise ValueError("Invalid shape or size")
    if kind == "circle":
        points = [(size * math.cos(angle * math.tau / 36), size * math.sin(angle * math.tau / 36))
                  for angle in range(36)]
    else:
        half = size / 2
        points = [(-half, -half), (half, -half), (half, half), (-half, half)]
    meters_per_lon = 111320 * math.cos(math.radians(lat))
    boundary = ",".join(f"{value:.8f}" for x, y in points
                        for value in (lon + x / meters_per_lon, lat + y / 111320))
    binary("netconvert", "--osm-files", source, "--keep-edges.by-vclass", "passenger",
           "--keep-edges.in-geo-boundary", boundary, "--output-file", net)
    return {"center": [lat, lon], "shape": kind, "size_m": size}


def flow_graph(net):
    root = ET.parse(net).getroot()
    lanes, endpoints = {}, {}
    for edge in root.findall("edge"):
        if edge.get("function"):
            continue
        id_ = edge.attrib["id"]
        endpoints[id_] = (edge.attrib["from"], edge.attrib["to"])
        for lane in edge.findall("lane"):
            allow = lane.get("allow", "all").split()
            deny = lane.get("disallow", "").split()
            lanes[id_, lane.attrib["index"]] = bool({"all", "passenger"} & set(allow)) and not (
                {"all", "passenger"} & set(deny))
    neighbors = collections.defaultdict(set)
    for con in root.findall("connection"):
        a, b = con.attrib["from"], con.attrib["to"]
        if lanes.get((a, con.get("fromLane"))) and lanes.get((b, con.get("toLane"))):
            neighbors[a].add(b)
    return endpoints, neighbors


def find_path(endpoints, neighbors, flow, real):
    if real:
        origin, via, target = (str(flow[k]) for k in ("from_node", "via_node", "to_node"))
        start = [edge for edge, (node, _) in endpoints.items() if node == origin]
        goal = {edge for edge, (_, node) in endpoints.items() if node == target}
    else:
        start, via, goal = [str(flow["from"])], None, {str(flow["to"])}
    queue = collections.deque([([edge], via is None or endpoints[edge][1] == via)
                               for edge in sorted(start) if edge in endpoints])
    seen = set()
    while queue:
        path, passed = queue.popleft()
        edge = path[-1]
        if (edge, passed) in seen:
            continue
        seen.add((edge, passed))
        if edge in goal and passed:
            return path
        for next_edge in sorted(neighbors[edge]):
            queue.append((path + [next_edge], passed or endpoints[next_edge][1] == via))
    raise ValueError("No drivable route for " + json.dumps(flow, ensure_ascii=False))


def build_flows(plan, net, routes, case):
    before = case.get("inputs", {}).get("input_routes")
    demands = plan.get("flows", [])
    if not before and not demands:
        return False
    replace = case["task"] == "edit" and plan.get("replace_flows") is True
    root = ET.parse(ROOT / before).getroot() if before and not replace else ET.Element("routes")
    endpoints, neighbors = flow_graph(net)
    old_routes = {r.attrib["id"]: r.get("edges", "").split() for r in root.findall("route")}
    for idx, flow in enumerate(demands):
        if case["task"] == "edit" and "edges" in flow:
            path = flow["edges"]
            if not isinstance(path, list) or not path or any(e not in endpoints for e in path):
                raise ValueError("Flow contains unknown road")
            if any(b not in neighbors[a] for a, b in zip(path, path[1:])):
                raise ValueError("Flow contains prohibited movement")
        else:
            path = find_path(endpoints, neighbors, flow, case["task"] == "real_map")
        for item in root.findall("flow"):
            old = old_routes.get(item.get("route"))
            if old and (old[0], old[-1]) == (path[0], path[-1]):
                root.remove(item)
        rate = float(flow["rate"])
        begin, end = float(flow.get("begin", 0)), float(flow["end"])
        if not all(math.isfinite(v) for v in (rate, begin, end)) or not (0 < rate <= 10000 and 0 <= begin < end <= 86400):
            raise ValueError("Invalid demand rate or interval")
        route_id = f"trafficforge_route_{idx}"
        ET.SubElement(root, "route", id=route_id, edges=" ".join(path))
        ET.SubElement(root, "flow", id=f"trafficforge_flow_{idx}", route=route_id,
                      vehsPerHour=str(rate), begin=str(begin), end=str(end))
    records = sorted(root.findall("flow"), key=lambda f: float(f.get("begin", 0)))
    for f in records:
        root.remove(f)
    root.extend(records)
    write_xml(routes, root)
    return True


def materialize(case, plan, folder):
    if not isinstance(plan, dict):
        raise ValueError("Expected a JSON object")
    net, routes = folder / "model.net.xml", folder / "model.rou.xml"
    output = {"status": "map_delivered", "net": net.name}
    task = case["task"]
    if task == "synthetic":
        build_synthetic(plan, folder, net)
    elif task == "edit":
        build_edit(plan, folder, net, case["inputs"])
    else:
        output["details"] = build_real(plan, folder, net)
    validation = ["--net-file", net, "--end", "1", "--route-steps", "0",
                  "--no-step-log", "true", "--duration-log.disable", "true"]
    binary("sumo", *validation)
    try:
        if build_flows(plan, net, routes, case):
            output["routes"] = routes.name
            binary("sumo", *validation, "--route-files", routes)
            output["flow_execution"] = "loaded"
    except (ValueError, KeyError, OSError, TypeError, IndexError, subprocess.TimeoutExpired) as exc:
        output.update(flow_execution="rejected", flow_error=str(exc))
    return output


def parse_plan(content):
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, re.S)
    return json.loads(fenced[1] if fenced else content)
