"""Extract five repeatable passenger-road snapshots from two frozen OSM regional PBFs."""
from collections import defaultdict
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
CACHE = HERE.parents[1] / ".deps"
sys.path.insert(0, str(CACHE / "train_tools"))
import osmium

CITIES = {"luxembourg": {"Luxembourg": (49.610,6.131), "Mersch": (49.749,6.106),
                         "Ettelbruck": (49.849,6.104)},
          "andorra": {"Andorra la Vella": (42.508,1.531), "Encamp": (42.535,1.582)}}
ROADS = set("motorway trunk primary secondary tertiary unclassified residential living_street service motorway_link trunk_link primary_link secondary_link tertiary_link road".split())


def extract(region, cities):
    os.chdir(CACHE)
    pbf = Path(f"{region}-train.osm.pbf")
    digest = hashlib.sha256(pbf.read_bytes()).hexdigest()
    stamp = str(osmium.io.Reader(str(pbf)).header().get("osmosis_replication_timestamp"))
    bounds = {}
    for city,(lat,lon) in cities.items():
        dy = 5700/111320
        dx = dy/math.cos(math.radians(lat))
        bounds[city] = [lat-dy,lon-dx,lat+dy,lon+dx]
    ways = defaultdict(dict)
    pois = defaultdict(dict)
    relations = defaultdict(list)
    coordinates = {}
    def inside(lat,lon,box):
        return box[0]<=lat<=box[2] and box[1]<=lon<=box[3]

    class Handler(osmium.SimpleHandler):
        def node(self,n):
            p = n.location
            if not any(inside(p.lat,p.lon,box) for box in bounds.values()):
                return
            tags = dict(n.tags)
            if not tags or not ("name" in tags or "name:en" in tags):
                return
            if not any(k in tags for k in ("amenity","tourism","railway","public_transport")):
                return
            for city,box in bounds.items():
                if inside(p.lat,p.lon,box):
                    pois[city][n.id] = tags

        def way(self,w):
            if w.tags.get("highway") not in ROADS:
                return
            pts = [(n.ref,n.location.lat,n.location.lon) for n in w.nodes if n.location.valid()]
            if len(pts)!=len(w.nodes):
                return
            for city,box in bounds.items():
                if any(inside(lat,lon,box) for _,lat,lon in pts):
                    ways[city][w.id] = ([i for i,_,_ in pts],dict(w.tags))
                    coordinates.update((i,(lat,lon)) for i,lat,lon in pts)

        def relation(self,r):
            if r.tags.get("type")!="restriction":
                return
            members=[(m.type,m.ref,m.role) for m in r.members]
            for city in cities:
                if all((k=="w" and i in ways[city]) or (k=="n" and i in coordinates) for k,i,_ in members):
                    relations[city].append((r.id,members,dict(r.tags)))

    Handler().apply_file(str(pbf), locations=True)
    missing = set().union(*(set(pois[c]) for c in cities))-coordinates.keys()

    road_node_tags={}
    class Points(osmium.SimpleHandler):
        def node(self,n):
            if n.id in missing:
                coordinates[n.id] = (n.location.lat,n.location.lon)
            if n.id in coordinates and len(n.tags):
                road_node_tags[n.id]=dict(n.tags)
    Points().apply_file(str(pbf))
    def tags(el,attrs):
        for k,v in sorted(attrs.items()):
            ET.SubElement(el,"tag", k=k,v=v)
    for city in cities:
        root = ET.Element("osm", version="0.6", generator="TrafficForge")
        ids = set(pois[city]).union(*(set(ns) for ns,_ in ways[city].values()))
        for i in sorted(ids):
            lat,lon = coordinates[i]
            el = ET.SubElement(root,"node",id=str(i),lat=str(lat),lon=str(lon))
            tags(el,road_node_tags.get(i,pois[city].get(i,{})))
        for i,(ns,attrs) in sorted(ways[city].items()):
            el = ET.SubElement(root,"way",id=str(i))
            for n in ns:
                ET.SubElement(el,"nd",ref=str(n))
            tags(el,attrs)
        for i,ms,attrs in sorted(relations[city]):
            if any(k=="n" and n not in ids for k,n,_ in ms):
                continue
            el=ET.SubElement(root,"relation",id=str(i))
            for k,n,role in ms:
                ET.SubElement(el,"member",type={"n":"node","w":"way"}[k],ref=str(n),role=role)
            tags(el,attrs)
        data = gzip.compress(ET.tostring(root,encoding="utf-8",xml_declaration=True),mtime=0)
        (HERE/f"{city}.osm.xml.gz").write_bytes(data)
        metadata = dict(city=city,center=cities[city],bbox_s_w_n_e=bounds[city],country=region,
            source_url=f"https://download.openstreetmap.fr/extracts/europe/{region}-latest.osm.pbf",
            source_sha256=digest, osm_timestamp=stamp, sha256=hashlib.sha256(data).hexdigest(),
            nodes=len(ids),ways=len(ways[city]))
        (HERE/f"{city}.json").write_text(json.dumps(metadata,indent=2)+"\n",encoding="utf8")
        print(city,len(ids),len(ways[city]),flush=True)


if __name__=="__main__":
    for region,cities in CITIES.items():
        extract(region,cities)
