"""Construct spatial selection tasks on the existing frozen OSM sites."""
from collections import defaultdict
from pathlib import Path
import hashlib
import json
import math
import random
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "dataset_design_v2"
RELEASE = "dataset_hard_v1"


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf8")


def point(row):
    return (row["lat"], row["lon"])


def distance(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    u = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742000 * math.asin(math.sqrt(u))


def name(row):
    return row["name"] + "（" + row["label"] + "）" if "name" in row else " × ".join(row["roads"])


def choose(target, sites, crossings, kind, rng):
    pos = point(target)
    different = {r["node_id"]: r for r in sites if r["node_id"] != target["node_id"]
                 and name(r) != name(target) and distance(pos, point(r)) > 30}
    neighbors = sorted(different.values(), key=lambda r: distance(pos, point(r)))[:24]
    anchors = [r for r in crossings if 40 < distance(pos, point(r))]
    anchors.sort(key=lambda r: distance(pos, point(r)))
    challenge_first = kind in ("minimax", "midpoint") and rng.random() < 0.75
    for attempt in range(5000):
        candidates = [target, *rng.sample(neighbors, min(2 + rng.randrange(2), len(neighbors)))]
        if len(candidates) < 3 or len({name(r) for r in candidates}) != len(candidates):
            continue
        pool_size = 100 if attempt < 100 else len(anchors)
        a, b = rng.sample(anchors[:pool_size], 2)
        if {a["node_id"], b["node_id"]} & {r["node_id"] for r in candidates} or point(a)==point(b):
            continue
        pa, pb = point(a), point(b)
        sign = 1 if pos[0] > pa[0] else -1
        pool = candidates
        if kind == "direction":
            pool = [r for r in candidates if (r["lat"]-pa[0])*sign > 0]
            if not 2 <= len(pool) < len(candidates):
                continue
        def metric(r):
            p = point(r)
            if kind == "minimax":
                return max(distance(p, pa), distance(p, pb))
            if kind == "midpoint":
                return distance(p, tuple((x+y)/2 for x, y in zip(pa, pb)))
            return distance(p, pa)
        rank = sorted(pool, key=metric)
        idx = int(kind=="backup")
        if rank[idx]["node_id"] != target["node_id"]:
            continue
        if challenge_first and attempt < 3500 and min(candidates, key=lambda r: distance(point(r), pa)) is target:
            continue
        gap = min(abs(metric(r)-metric(target)) for r in rank if r is not target)
        if gap < 15:
            continue
        rng.shuffle(candidates)
        return candidates, a, b, sign, round(gap, 2)
    raise ValueError(f"no unique selection for {target['id']}")


def flow_away_from_candidates(net_path, candidates, target, coordinates, rng):
    network = ET.parse(net_path).getroot()
    edges = {e.get("id"): e for e in network.findall("edge") if not e.get("function")}
    def passenger(element):
        allow = element.get("allow")
        return ((allow is None or bool({"all", "passenger"} & set(allow.split())))
                and not {"all", "passenger"} & set(element.get("disallow", "").split()))
    options = {}
    blocked = {c["node_id"] for c in candidates}
    for link in network.findall("connection"):
        a, b = link.get("from"), link.get("to")
        if a not in edges or b not in edges or not passenger(link):
            continue
        first, last = edges[a], edges[b]
        nodes = (first.get("from"), first.get("to"), last.get("to"))
        if (nodes[1] != last.get("from") or len(set(nodes)) != 3
                or blocked.intersection(nodes) or any(n not in coordinates for n in nodes)):
            continue
        lanes = (first.findall("lane")[int(link.get("fromLane"))],
                 last.findall("lane")[int(link.get("toLane"))])
        if not all(passenger(lane) for lane in lanes):
            continue
        options.setdefault(nodes, set()).add((a, b))
    # A three-node instruction should uniquely identify the two directed edges.
    options = [(nodes, next(iter(routes))) for nodes, routes in sorted(options.items()) if len(routes) == 1]
    if not options:
        raise ValueError("no unambiguous passenger route independent of candidate nodes")
    others = [point(c) for c in candidates if c["node_id"] != target["node_id"]]
    rng.shuffle(options)
    def priority(option):
        location = coordinates[option[0][1]]
        delta = distance(location, point(target))
        return (min(distance(location, p) for p in others) < delta, delta >= 150)
    nodes, route = max(options, key=priority)
    return {"osm_start_node": nodes[0], "node": nodes[1], "osm_end_node": nodes[2], "route": list(route)}


def build(stage, smoke):
    catalog = {f.stem: read(f) for f in (OLD/"mined_real_locations").glob("*.jsonl")}
    places = read(OLD/"work_real_landmarks/selected_locations.jsonl")
    tag_labels = {tuple(r["tag"]):r["label"] for r in places}
    selected = {r["id"]:r for r in places+read(OLD/"work_real_mined/selected_locations.jsonl")}
    facilities = defaultdict(list)
    for r in places:
        facilities[r["source_id"]].append(r)
    raw = {}
    for src in catalog:
        directory = ROOT/"data_1_3km/artifacts"/src
        snap = directory/"source.osm.xml"
        assert hashlib.sha256(snap.read_bytes()).hexdigest()==json.loads((directory/"download.json").read_text())["sha256"]
        tree=ET.parse(snap)
        raw[src]={n.get("id"):(float(n.get("lat")),float(n.get("lon"))) for n in tree.getroot().iterfind("node")}
        known = {r["node_id"] for r in facilities[src]}
        for n in tree.getroot().iterfind("node"):
            tags={t.get("k"):t.get("v") for t in n.findall("tag")}
            title=tags.get("name:en") or tags.get("name")
            category=next((v for (k,val),v in tag_labels.items() if tags.get(k)==val), None)
            if category and title and n.get("id") not in known:
                lat,lon=raw[src][n.get("id")]
                facilities[src].append(dict(node_id=n.get("id"),name=title,label=category,lat=lat,lon=lon))
        del tree
    lookups = {}
    lookup_dir = stage/"lookup"
    lookup_dir.mkdir(exist_ok=True)
    for src, crossings in catalog.items():
        # A single frozen, city-wide gazetteer serves all queries; its records
        # contain no test IDs, selected centers or distance rankings.
        by_name = defaultdict(dict)
        for obj in crossings + facilities[src]:
            by_name[name(obj)][obj["node_id"]] = obj
        terms = {}
        entries = []
        for title, matches in sorted(by_name.items()):
            for seq,(node,obj) in enumerate(sorted(matches.items()),1):
                key = title if len(matches)==1 else f"{title}〔同名点{seq}〕"
                terms[title,node] = key
                entries.append({"place":key,"lat":obj["lat"],"lon":obj["lon"],"osm_node":node})
        lookups[src] = terms
        write_rows(lookup_dir/(src+".jsonl"),entries)
    public, refs = [], []
    for i, old in enumerate(read(OLD/"work_real_traffic/samples.jsonl")):
        t=selected[old["id"]]; src=t["source_id"]; city=t["source_query"]
        kind={"named_facility":"minimax","intersection":"backup","coordinate":"midpoint","road_near":"direction"}[old["input_type"]]
        sites=facilities[src] if kind=="minimax" else catalog[src]
        anchors=list(catalog[src])
        # The dispatch GPS fixes may also lie between named junctions.
        if kind == "minimax":
            local=sorted(raw[src].items(),key=lambda pair:distance(point(t),pair[1]))
            anchors.extend(dict(node_id=node,lat=lat,lon=lon,name="现场定位点",label="WGS84")
                           for node,(lat,lon) in local[3:180:5])
        cs,a,b,sign,gap=choose(t,sites,anchors,kind,random.Random("hard-v1-"+old["id"]))
        for r in cs+[a,b]:
            assert raw[src][r["node_id"]]==point(r)
        fmt=lambda r:f"{name(r)}（{r['lat']:.7f}, {r['lon']:.7f}）"
        if kind=="minimax":
            task=f"两处接驳点是{fmt(a)}和{fmt(b)}。从备选设施中选一个集合点，使它到较远的那处接驳点的距离最小。"
        elif kind=="backup":
            task=f"巡查起点为{fmt(a)}。最近的备选路口已由另一组负责，以距离起点第二近的备选路口为中心。"
        elif kind=="midpoint":
            task=f"两份现场定位为 WGS84 {point(a)} 和 {point(b)}。分别取纬度、经度的算术平均，再选离该中点最近的备选路口作为中心。"
        else:
            side="北" if sign==1 else "南"
            task=f"作业线从{fmt(a)}向{side}展开。只考虑位于起点正{side}一侧（按纬度判断）的备选路口，选择其中距起点最近者。"
        e=dict(old["expected"]); size=e["size_m"]
        scope=f"直径 {size*2/1000:g} 公里的圆形" if e["shape"]=="circle" else f"周长 {size*4/1000:g} 公里的正方形"
        prompt=f"{city}。{task} 在所选位置提取{scope}机动车路网，按 SUMO 地理边界筛选整条道路。使用地表直线距离。请在随题城市 OSM 索引中查询以下备选地点的位置："+ "；".join(lookups[src][name(r),r["node_id"]] for r in cs)+"。"
        ident=f"hard-real-{i:03d}"; artifacts={k:v for k,v in old["artifacts"].items() if k not in ("reference_routes","sumo_config")}
        if "traffic" in e:
            flow=flow_away_from_candidates(ROOT/artifacts["reference_net"], cs, t, raw[src], random.Random(ident))
            route=flow["route"]; rate=e["traffic"]["vehicles_per_hour"]; cut=[900,1200,1800][i%3]
            windows=[(0,cut,rate),(cut,3600,2*rate)]
            prompt+=(f" 另在所取路网中，从 OSM 节点 {flow['osm_start_node']} 经相邻节点 {flow['node']} 直接驶向节点 {flow['osm_end_node']}。"
                     f"首 {cut//60} 分钟每小时 {rate} 辆，随后至第 60 分钟流率翻倍，均沿同一方向。")
            folder=stage/"references"/ident;folder.mkdir(parents=True)
            routes=ET.Element("routes");ET.SubElement(routes,"route",id="service",edges=" ".join(route))
            for n,(start,end,r) in enumerate(windows):
                ET.SubElement(routes,"flow",id=f"f{n}",route="service",begin=str(start),end=str(end),vehsPerHour=str(r))
            p=folder/"demand.rou.xml";ET.ElementTree(routes).write(p,encoding="utf-8",xml_declaration=True)
            artifacts["reference_routes"]=f"{RELEASE}/references/{ident}/demand.rou.xml"
            e["traffic"]={k:v for k,v in flow.items() if k not in ("begin_s","end_s","vehicles_per_hour")}
            e["traffic"]["windows"]=[{"begin_s":s,"end_s":end,"vehicles_per_hour":r} for s,end,r in windows]
        else:
            p=None
        smoke(ROOT/artifacts["reference_net"],p)
        case={"id":ident,"task":"real_map","instruction":prompt,"inputs":{"lookup_catalog":f"{RELEASE}/lookup/{src}.jsonl",
                      "osm_snapshot":artifacts["osm_snapshot"]}}
        public.append(case)
        refs.append({**case,"source_case":old["id"],"source_group":src,"category":kind,"decision_margin_m":gap,
                     "selection":{"candidate_keys":[lookups[src][name(r),r["node_id"]] for r in cs],
                                  "anchor_a":point(a),"anchor_b":point(b) if kind in ("minimax","midpoint") else None,
                                  "latitude_sign":sign if kind=="direction" else None},
                     "expected":e,"artifacts":artifacts})
    return public,refs
