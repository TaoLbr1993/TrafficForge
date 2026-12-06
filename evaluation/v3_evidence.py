"""Prepare observations for the binary judge on the 300-case TrafficForge dataset."""
import math
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

from maps import Network, evidence as map_evidence, extent, render
from range_check import numeric_range, positive, tolerance
from v2 import ROOT


def range_evidence(case, expected, receipt, net, base, alpha):
    """Compare circle radii or square side lengths, in the requested convention."""
    requested = positive(expected["size_m"])
    a = Decimal(str(tolerance(alpha)))
    lo, hi = requested * (1 - a), requested * (1 + a)
    circle = expected["shape"] == "circle"
    result = {"pass": False, "dimension": "radius" if circle else "side_length",
              "requested_m": float(requested), "alpha": float(a),
              "inclusive_interval_m": [float(lo), float(hi)]}
    if net is None:
        return {**result, "reason": "No delivered network"}
    details = receipt.get("details") or {}
    shape = details.get("shape")
    size = positive(details.get("size_m"))
    if shape in ("rectangle", "circle") and size is not None:
        half_width = size if shape == "circle" else size / 2
        source = "execution.details.size_m"
    else:
        # The pilot adapter records a half-width, including for its bbox downloads.
        adapter_case = {**case, "expected": {"radius_m": str(requested if circle else requested / 2)}}
        prediction = {k: receipt[k] for k in ("trace", "range_metadata") if k in receipt}
        check = numeric_range(adapter_case, {**prediction, "net": str(net)}, base, alpha)
        if "measured_m" not in check:
            return {**result, "reason": check["reason"]}
        half_width = Decimal(str(check["measured_m"]))
        source, shape = check["source"], check["query_shape"]
    measured = half_width if circle else 2 * half_width
    if not math.isfinite(float(measured)):
        return {**result, "reason": "Invalid executed distance"}
    return {**result, "pass": lo <= measured <= hi, "measured_m": float(measured),
            "execution_shape": shape, "source": source}


def small_network(net, limit=150):
    roads = {}
    for key in sorted(net.edges)[:limit]:
        a, b = net.endpoints[key]
        roads[key] = {"from": a, "to": b, "lane_speeds_mps": net.edges[key]}
    junctions = {n: [*net.nodes[n], net.types[n]] for n in sorted(net.nodes)[:limit]}
    return {"stats": net.stats(), "junctions_xy_type": junctions, "roads": roads,
            "lane_connections": sorted(net.links)[:limit],
            "list_limit": limit}


def differences(before, after):
    def describe(a, b):
        keys = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
        return {"count": len(keys), "examples": [
            {"id": k, "before": a.get(k), "after": b.get(k)} for k in keys[:25]]}
    def road_geometry(net):
        offset = 0
        roads = {}
        for key, speeds in net.edges.items():
            lanes = net.lines[offset:offset + len(speeds)]
            roads[key] = tuple(tuple((round(x, 2), round(y, 2)) for x, y in line) for line in lanes)
            offset += len(speeds)
        return roads
    old, new = road_geometry(before), road_geometry(after)
    reshaped = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
    return {"lane_speeds_mps": describe(before.edges, after.edges),
            "endpoints": describe(before.endpoints, after.endpoints),
            "junction_controls": describe(before.types, after.types),
            "reshaped_road_count": len(reshaped), "reshaped_road_ids_first_25": reshaped[:25],
            "removed_connections_first_25": sorted(before.links - after.links)[:25],
            "added_connections_first_25": sorted(after.links - before.links)[:25]}


def demand(path, network):
    if not path or not path.is_file():
        return {"present": False}
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return {"present": True, "error": "invalid routes XML"}
    routes = {r.get("id"): r.get("edges", "").split() for r in root.findall("route")}
    rows = []
    for tag in root:
        if tag.tag not in ("flow", "trip", "vehicle"):
            continue
        inline = tag.find("route")
        path_edges = (inline.get("edges", "").split() if inline is not None
                      else routes.get(tag.get("route"), []))
        row = {"kind": tag.tag, **tag.attrib, "path_edges": path_edges[:100]}
        if network and path_edges:
            row["path_nodes"] = [network.endpoints.get(path_edges[0], (None, None))[0],
                                 *(network.endpoints.get(k, (None, None))[1] for k in path_edges[:100])]
        rows.append(row)
    return {"present": True, "count": len(rows), "first_100": rows[:100]}


def make_packet(case, label, receipt, base, net_path, folder, alpha):
    expected = label["expected"]
    facts = {"execution_status": receipt["status"]}
    packet = {"task": case["task"], "instruction": case["instruction"], "expected": expected,
              "evidence": facts, "images": []}
    if case["task"] == "real_map":
        facts["range_check"] = range_evidence(case, expected, receipt, net_path, base, alpha)
    if net_path is None:
        facts["delivered_network"] = False
        facts["execution_reason"] = str(receipt.get("detail") or receipt.get("reason") or "")[:600]
        return packet
    try:
        candidate = Network(net_path)
    except (ET.ParseError, ValueError, KeyError, IndexError) as exc:
        facts.update(delivered_network=False, execution_reason=f"unreadable network: {exc}")
        return packet
    facts["delivered_network"] = True
    if case["task"] == "real_map":
        reference = Network(ROOT / label["artifacts"]["reference_net"])
        facts.update(map_evidence(case, candidate, reference, folder))
        details = receipt.get("details") or {}
        facts["executed_region"] = {k: details[k] for k in ("center", "shape") if k in details}
        packet["images"].append("reference.png")
    else:
        facts["output_network"] = small_network(candidate)
        bounds = extent(candidate.lines)
        if case["task"] == "edit":
            original = Network(ROOT / case["inputs"]["input_net"])
            facts["input_network"] = small_network(original)
            facts["changes_from_input"] = differences(original, candidate)
            bounds = extent(original.lines + candidate.lines)
            render(original.lines, bounds).save(folder / "reference.png")
            packet["images"].append("reference.png")
            if "input_routes" in case["inputs"]:
                facts["input_traffic"] = demand(ROOT / case["inputs"]["input_routes"], original)
        render(candidate.lines, bounds).save(folder / "candidate.png")
    packet["images"].append("candidate.png")
    routes = receipt.get("routes")
    facts["output_traffic"] = demand(base / routes if routes else None, candidate)
    facts["traffic_load_record"] = receipt.get("flow_execution")
    return packet
