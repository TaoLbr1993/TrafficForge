"""Check the hard release from its public inputs and optionally prepare all gold v3 packets."""
import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from hard_real import ROOT, RELEASE, read, write_rows


def angle(a, b):
    lat, lon = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    delta = lon2 - lon
    y = math.hypot(math.cos(lat2) * math.sin(delta),
                   math.cos(lat) * math.sin(lat2) - math.sin(lat) * math.cos(lat2) * math.cos(delta))
    x = math.sin(lat) * math.sin(lat2) + math.cos(lat) * math.cos(lat2) * math.cos(delta)
    return math.atan2(y, x)


def selection(case, ref, catalog):
    s, expected = ref["selection"], ref["expected"]
    candidates = [catalog[key] for key in s["candidate_keys"]]
    assert all(key in case["instruction"] for key in s["candidate_keys"])
    a, b = s["anchor_a"], s["anchor_b"]
    points = {x["osm_node"]: (x["lat"], x["lon"]) for x in candidates}
    target = str(expected.get("osm_id") or expected["osm_intersection_node_id"])
    if "traffic" in expected:
        flow = expected["traffic"]
        assert not points.keys() & {flow["node"], flow["osm_start_node"], flow["osm_end_node"]}
    kind = ref["category"]
    nearest = min(points, key=lambda n: angle(points[n], a))
    pool = points
    if kind == "direction":
        pool = {n: p for n, p in points.items() if (p[0] - a[0]) * s["latitude_sign"] > 0}
        assert 2 <= len(pool) < len(points)
    def score(p):
        if kind == "minimax":
            return max(angle(p, a), angle(p, b))
        if kind == "midpoint":
            return angle(p, [(u + v) / 2 for u, v in zip(a, b)])
        return angle(p, a)
    rank = sorted(pool, key=lambda n: score(pool[n]))
    assert rank[int(kind == "backup")] == target
    assert points[target] == (expected["center_lat"], expected["center_lon"])
    margin = min(abs(score(pool[n]) - score(pool[target])) for n in pool if n != target) * 6371000
    assert abs(margin - ref["decision_margin_m"]) < 0.006 and margin >= 15
    return nearest == target


def network(net):
    root = ET.parse(net).getroot()
    roads = {e.get("id"): (e.get("from"), e.get("to"), tuple(l.get("speed") for l in e.findall("lane")))
             for e in root.findall("edge") if not e.get("function")}
    controls = {j.get("id"): j.get("type") for j in root.findall("junction") if not j.get("id").startswith(":")}
    turns = {(c.get("from"), c.get("to")) for c in root.findall("connection")
             if c.get("from") in roads and c.get("to") in roads}
    return roads, controls, turns


def demand(routes):
    root = ET.parse(routes).getroot()
    paths = {r.get("id"): r.get("edges") for r in root.findall("route")}
    return sorted((paths[f.get("route")], float(f.get("begin")), float(f.get("end")), float(f.get("vehsPerHour")))
                  for f in root.findall("flow"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="render and verify every reference via the normal local v3 entry point")
    args = parser.parse_args()
    folder = ROOT / RELEASE
    public, refs = (read(folder / p) for p in ("public.jsonl", "references.jsonl"))
    report = json.loads((folder / "validation.json").read_bytes())
    for prefix in ("public", "references"):
        assert hashlib.sha256((folder / (prefix + ".jsonl")).read_bytes()).hexdigest() == report[prefix + "_sha256"]
    assert len(public) == len(refs) == len({p["id"] for p in public}) == 300
    catalogs, manifest, naive = {}, [], Counter()
    edits = 0
    for case, ref in zip(public, refs):
        assert (case["id"], case["task"], case["instruction"]) == (ref["id"], ref["task"], ref["instruction"])
        files = {k: ROOT / v for k, v in ref["artifacts"].items()}
        assert all(p.is_file() for p in files.values())
        receipt = {"id": case["id"], "task": case["task"], "status": "ok", "net": str(files["reference_net"])}
        if "reference_routes" in files:
            receipt.update(routes=str(files["reference_routes"]), flow_execution="loaded")
        if case["task"] == "real_map":
            path = ROOT / case["inputs"]["lookup_catalog"]
            if path not in catalogs:
                catalogs[path] = {x["place"]: x for x in read(path)}
            naive[ref["category"]] += selection(case, ref, catalogs[path])
            e = ref["expected"]
            receipt["details"] = {"center": [e["center_lat"], e["center_lon"]], "shape": e["shape"], "size_m": e["size_m"]}
        if case["task"] == "edit":
            changes_roads = network(files["input_net"]) != network(files["reference_net"])
            changes_traffic = demand(files["input_routes"]) != demand(files["reference_routes"])
            assert (changes_roads, changes_traffic) == {
                "shortcut": (True, True), "closure": (True, True), "capacity": (True, False),
                "turn_control": (True, False), "timed_transfer": (False, True),
            }[ref["category"]], ref["id"]
            edits += 1
        manifest.append(receipt)
    print(f"100 unique public location decisions; nearest-to-first-anchor control: {dict(naive)}; {edits} changed edits", flush=True)
    if args.prepare:
        with tempfile.TemporaryDirectory(dir=ROOT) as work:
            work = Path(work)
            write_rows(work / "gold.jsonl", manifest)
            out = work / "prepared"
            subprocess.run([sys.executable, str(ROOT / "evaluation/v3.py"), "prepare", "--dataset-dir", str(folder),
                            "--predictions", str(work / "gold.jsonl"), "--out", str(out)], cwd=ROOT, check=True)
            items = read(out / "items.jsonl")
            assert len(items) == len(refs)
            for x in items:
                packet = json.loads((out / "cases" / x["id"] / "packet.json").read_bytes())
                facts = packet["evidence"]
                assert facts["delivered_network"]
                if x["task"] == "real_map":
                    assert facts["range_check"]["pass"]
            print("300 reference networks delivered; all 100 real reference scope checks passed")

if __name__ == "__main__":
    main()
