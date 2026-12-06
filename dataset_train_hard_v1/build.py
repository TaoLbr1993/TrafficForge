"""Build deterministic SFT records and compact edit inputs. Run from any working directory."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gc
import random
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
from build_support import CACHE, HERE, City, dump, load_rows
from tasks import synthetic, real
from edit_tasks import edit

def write_line(f,obj):
    f.write(dump(obj)+"\n")

def packed(z,name,data):
    z.writestr(ZipInfo(name,(2000,1,1,0,0,0)),data,compress_type=ZIP_DEFLATED,compresslevel=6)

def build(workers):
    with ThreadPoolExecutor(workers) as pool:
        if not (CACHE/"synthetic.jsonl").exists():
            path=CACHE/"synthetic.tmp"
            with path.open("w",encoding="utf8",newline="\n") as f:
                for row in pool.map(synthetic,range(2000)):
                    write_line(f,row)
            path.replace(CACHE/"synthetic.jsonl")
        used=Counter()
        for k,meta in enumerate(sorted((HERE/"sources").glob("*.json"))):
            real_path=CACHE/(meta.stem+".real.jsonl")
            edit_path=CACHE/(meta.stem+".edit.jsonl")
            inputs=CACHE/(meta.stem+".inputs.zip")
            if real_path.exists() and edit_path.exists() and inputs.exists():
                for row in load_rows(real_path):
                    import json
                    used[json.loads(row["messages"][2]["content"])["center_node"]]+=1
                continue
            city=City(meta)
            print(city.name,{k:len(v) for k,v in city.pools.items()},flush=True)
            indices=list(range(k*400,(k+1)*400))
            if not real_path.exists():
                tmp=real_path.with_suffix(".tmp")
                with tmp.open("w",encoding="utf8",newline="\n") as f:
                    for i in indices:
                        write_line(f,real(i,city,used))
                tmp.replace(real_path)
            else:
                import json
                for row in load_rows(real_path):
                    used[json.loads(row["messages"][2]["content"])["center_node"]]+=1
            if not edit_path.exists() or not inputs.exists():
                tmp=edit_path.with_suffix(".tmp")
                with tmp.open("w",encoding="utf8",newline="\n") as f,ZipFile(inputs.with_suffix(".tmp"),"w") as z:
                    for j,(row,net,rou) in enumerate(pool.map(lambda i:edit(i,city),indices)):
                        write_line(f,row)
                        packed(z,row["id"]+"/input.net.xml",net)
                        packed(z,row["id"]+"/input.rou.xml",rou)
                        if j%100==99: print(city.name,"edit",j+1,flush=True)
                inputs.with_suffix(".tmp").replace(inputs)
                tmp.replace(edit_path)
            city.near.cache_clear()
            city.near_moves.cache_clear()
            del city
            gc.collect()
    rows=load_rows(CACHE/"synthetic.jsonl")
    for kind in ("real","edit"):
        for f in sorted(CACHE.glob("*."+kind+".jsonl")):
            rows.extend(load_rows(f))
    assert len(rows)==len({r["id"] for r in rows})==6000
    random.Random(20261130).shuffle(rows)
    with (HERE/"train.jsonl").open("w",encoding="utf8",newline="\n") as f:
        for row in rows:
            write_line(f,row)
    with ZipFile(HERE/"edit_inputs.zip","w") as out:
        for f in sorted(CACHE.glob("*.inputs.zip")):
            with ZipFile(f) as src:
                for item in src.namelist():
                    packed(out,item,src.read(item))
    print("Assembled 6000",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--workers",type=int,default=6)
    build(parser.parse_args().workers)
