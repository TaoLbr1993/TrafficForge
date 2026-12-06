"""Build the hard revision without changing the v2 benchmark."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

import hard_edit
import hard_real
from hard_real import ROOT, OLD, RELEASE, read, write_rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sumo",default="sumo")
    parser.add_argument("--netconvert",default="netconvert")
    parser.add_argument("--workers",type=int,default=3)
    args=parser.parse_args()
    output=ROOT/RELEASE
    if output.exists():
        raise SystemExit(f"{output} already exists; use a fresh checkout to rebuild")
    def call(cmd):
        result=subprocess.run(list(map(str,cmd)),capture_output=True,timeout=120)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8",errors="replace")[-1200:])
    def smoke(net,routes):
        cmd=[args.sumo,"-n",net,"--end","1","--route-steps","0","--no-step-log","true"]
        if routes:cmd+=["--route-files",routes]
        call(cmd)
    def convert(argv):call([args.netconvert,*argv])
    samples=read(OLD/"work_real_traffic/samples.jsonl")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stage=Path(tmp)/RELEASE;stage.mkdir()
        pubreal,refreal=hard_real.build(stage,smoke)
        print("real",len(pubreal),flush=True)
        def edit(i, used=frozenset()):
            failures=[]
            # A cul-de-sac can serve a query task but cannot support a closure
            # with an alternative route. Try other frozen maps in stable order.
            for offset in range(len(samples)):
                src=samples[(i+offset*17)%len(samples)]
                with tempfile.TemporaryDirectory(dir=stage) as attempt:
                    trial=Path(attempt)
                    try:
                        pair=hard_edit.build_one(i,src,trial,convert,smoke)
                        if tuple(pair[1]["patch_edge_ids"]) in used:
                            continue
                    except (ValueError, AssertionError, RuntimeError) as exc:
                        failures.append(f"{src['id']}: {type(exc).__name__}: {exc}")
                        continue
                    for part in ("inputs","references"):
                        parent=stage/part
                        parent.mkdir(exist_ok=True)
                        folder=trial/part/pair[0]["id"]
                        folder.replace(parent/folder.name)
                    return pair
            raise RuntimeError(f"case {i}: no validated map. {failures[:6]}")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            edits=list(pool.map(edit,range(100)))
        accepted=set()
        for index,(case,ref) in enumerate(edits):
            key=tuple(ref["patch_edge_ids"])
            if key in accepted:
                with tempfile.TemporaryDirectory(dir=stage) as backup:
                    for part in ("inputs","references"):
                        (stage/part/case["id"]).rename(Path(backup)/part)
                    edits[index]=edit(index,accepted)
                key=tuple(edits[index][1]["patch_edge_ids"])
            accepted.add(key)
        print("edit",len(edits),flush=True)
        pubs=read(OLD/"pilot_views/synthetic_public.jsonl")+pubreal+[p for p,_ in edits]
        refs=read(OLD/"work_synthetic/full_samples.jsonl")+refreal+[r for _,r in edits]
        unique_patches={tuple(r["patch_edge_ids"]) for _,r in edits}
        assert len(unique_patches)==100
        assert len(pubs)==300 and len({x["id"] for x in pubs})==300
        assert [p['id'] for p in pubs]==[r['id'] for r in refs]
        for p,r in zip(pubs,refs):
            assert p['instruction']==r['instruction']
            for rel in list(p.get('inputs',{}).values())+list(r['artifacts'].values()):
                path=Path(rel)
                assert (stage.joinpath(*path.parts[1:]) if path.parts[0]==RELEASE else ROOT/path).is_file(),path
        write_rows(stage/"public.jsonl",pubs);write_rows(stage/"references.jsonl",refs)
        report={"release":RELEASE,"counts":dict(Counter(x["task"] for x in pubs)),
                "real_categories":dict(Counter(x["category"] for x in refreal)),
                "real_facility_or_crossing_nodes":len({str(x["expected"].get("osm_id") or x["expected"]["osm_intersection_node_id"]) for x in refreal}),
                "real_with_two_demand_windows":sum("traffic" in x["expected"] for x in refreal),
                "minimum_margin_m":min(x["decision_margin_m"] for x in refreal),
                "unique_edit_patches":len(unique_patches),"edit_categories":dict(Counter(x["category"] for _,x in edits)),
                "sumo":subprocess.check_output([args.sumo,"--version"],encoding="utf8").splitlines()[0],
                "public_sha256":hashlib.sha256((stage/"public.jsonl").read_bytes()).hexdigest(),
                "references_sha256":hashlib.sha256((stage/"references.jsonl").read_bytes()).hexdigest()}
        (stage/"validation.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        stage.rename(output)
        print(json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":main()
