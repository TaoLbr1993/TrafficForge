"""Shared benchmark protocol and OSM indices used by the training set builder."""
from collections import Counter, defaultdict
import functools
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = ROOT / ".deps/train_hard_v1"
CACHE.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(HERE/"protocol_v1"))
import adapter
import build_synthetic
from hard_real import distance
import hard_edit

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",",":"), allow_nan=False)

def load_rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s]

def flow(path,rate,begin=0,end=3600):
    return dict(edges=list(path),rate=rate,begin=begin,end=end)

def messages(task, instruction, supplement, plan):
    fmt = adapter.FORMATS[task]
    if task=="real_map":
        fmt = fmt.replace("city 可为 Berlin、Paris、New York、Tokyo、Amsterdam、Vienna。","城市使用题面所给名称。")
    return [{"role":"system","content":adapter.SYSTEM},
            {"role":"user","content":instruction+"\n\n"+fmt+supplement},
            {"role":"assistant","content":dump(plan)}]

def record(task,idx,kind,msg,**info):
    return dict(id=f"train-{task}-{idx:04d}",task=task,subtype=kind,split="train",messages=msg,**info)

def position(row):
    return row["lat"],row["lon"]

class City:
    def __init__(self, meta_path):
        self.meta=json.loads(meta_path.read_text(encoding="utf8"))
        self.name=self.meta["city"]
        self.source=meta_path.with_name(self.name+".osm.xml.gz")
        assert hashlib.sha256(self.source.read_bytes()).hexdigest()==self.meta["sha256"]
        with gzip.open(self.source,"rb") as f:
            osm=ET.parse(f).getroot()
        points={}
        facilities=[]
        for n in osm.findall("node"):
            nid=n.get("id")
            pt=(float(n.get("lat")),float(n.get("lon")))
            points[nid]=pt
            tags={t.get("k"):t.get("v") for t in n.findall("tag")}
            name=tags.get("name:en") or tags.get("name")
            typ=next((tags[k] for k in ("amenity","tourism","railway","public_transport") if k in tags),None)
            if name and typ:
                facilities.append((nid,f"{name}（{typ}）"))
        names=defaultdict(set)
        for way in osm.findall("way"):
            tag={t.get("k"):t.get("v") for t in way.findall("tag")}
            name=tag.get("name")
            if name and tag.get("access") not in ("private","no") and tag.get("highway")!="service":
                for nd in way.findall("nd"):
                    names[nd.get("ref")].add(name)
        crossings=[(nid," × ".join(sorted(v)[:2])) for nid,v in sorted(names.items()) if len(v)>=2]
        self.pools={}
        for kind,data in [("cross",crossings),("poi",facilities)]:
            selected=[(n,s) for n,s in data if distance(self.meta["center"],points[n])<=2450 and not any(c in s for c in "；。\n")]
            totals=Counter(s for n,s in selected)
            self.pools[kind]=[dict(place=s if totals[s]==1 else f"{s}〔OSM {n}〕",
                                     lat=points[n][0],lon=points[n][1],osm_node=n) for n,s in selected]
            if len(self.pools[kind])<4:
                raise ValueError((self.name,kind,len(selected)))
        self.points=points
        net=CACHE/(self.name+"-"+self.meta["sha256"][:10]+".net.xml")
        if not net.exists():
            adapter.binary("netconvert","--osm-files",self.source,"--keep-edges.by-vclass","passenger","--output-file",net)
        self.root=ET.parse(net).getroot()
        self.edges=hard_edit.edges_of(self.root)
        self.junctions={j.get("id"):j for j in self.root.findall("junction")}
        self.ends,self.succ=adapter.flow_graph(net)
        self.adj=defaultdict(set)
        for eid,(a,b) in self.ends.items():
            self.adj[a].add(eid)
            self.adj[b].add(eid)
        self.ordered=sorted(self.ends)
        opts=defaultdict(list)
        for e in self.ordered:
            a,b=self.ends[e]
            for f in sorted(self.succ[e]):
                c=self.ends[f][1]
                if len({a,b,c})==3 and all(n in points for n in (a,b,c)):
                    opts[a,b,c].append((e,f))
        self.move_grid=defaultdict(list)
        for ns,ef in opts.items():
            if len(ef)==1:
                y,x=points[ns[1]]
                self.move_grid[math.floor(y*200),math.floor(x*200)].append(ns)

    @functools.lru_cache(maxsize=4096)
    def near(self, near_id, pool):
        return sorted(self.pools[pool], key=lambda r:distance(self.points[near_id],position(r)))[:48]

    @functools.lru_cache(maxsize=4096)
    def near_moves(self, center_id):
        lat,lon=self.points[center_id]
        def close(n):
            y,x=self.points[n]
            return abs(y-lat)<0.0024 and abs(x-lon)<0.0024/math.cos(math.radians(lat))
        y,x=math.floor(lat*200),math.floor(lon*200)
        return [ns for iy in range(y-1,y+2) for ix in range(x-1,x+2)
                for ns in self.move_grid[iy,ix] if all(close(n) for n in ns)]
