"""Compile every requested geographic crop and check both SUMO demand windows."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
from build_support import CACHE, HERE, dump, load_rows
from replay import geo_plan

def check(row):
    with tempfile.TemporaryDirectory() as tmp:
        try:
            geo_plan(row,json.loads(row["messages"][2]["content"]),Path(tmp))
            return dict(id=row["id"],passed=True)
        except Exception as exc:
            return dict(id=row["id"],passed=False,error=f"{type(exc).__name__} {exc}")

def check_file(path,workers):
    key=hashlib.sha256(path.read_bytes()).hexdigest()
    dest=CACHE/(path.stem+"."+key[:10]+".checks.jsonl")
    rows=load_rows(path)
    done={r["id"]:r for r in load_rows(dest) if r["passed"]} if dest.exists() else {}
    with ThreadPoolExecutor(workers) as pool,dest.open("a",encoding="utf8",newline="\n") as f:
        for j,r in enumerate(pool.map(check,[row for row in rows if row["task"]=="real_map" and row["id"] not in done])):
            f.write(dump(r)+"\n")
            if not r["passed"] or (j+1)%50==0:
                print(path.stem,j+1,r,flush=True)
                f.flush()
    return dest

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("path",nargs="*",type=Path)
    parser.add_argument("--workers",type=int,default=4)
    args=parser.parse_args()
    for p in args.path or [HERE/"train.jsonl"]:
        check_file(p,args.workers)
