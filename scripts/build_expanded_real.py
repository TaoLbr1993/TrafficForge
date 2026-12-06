"""Build a separate 1–3 km real-map dataset from fresh OSM extracts."""
import argparse
import datetime as dt
import hashlib
import json
import math
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from build_pilot import HEADERS, ROOT, rel, remove_local_build_comment

OUT = ROOT / 'data_1_3km'
SIZES = {'train-place-00':1000, 'train-place-01':2000, 'train-place-02':3000,
         'train-place-03':1000, 'dev-place-04':2000, 'test-place-05':3000}
ENDPOINTS = ('https://overpass-api.de/api/interpreter',
             'https://overpass.private.coffee/api/interpreter',
             'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
             'https://api.openstreetmap.fr/oapi/interpreter')


def command(args, timeout=300):
    result = subprocess.run([str(x) for x in args], capture_output=True, text=True, encoding='utf8', errors='replace', timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr[-3000:]}')
    return result.stdout


def bbox(lon, lat, half_m):
    dy=half_m/111320
    dx=dy/math.cos(math.radians(lat))
    return [round(lon-dx,7),round(lat-dy,7),round(lon+dx,7),round(lat+dy,7)]


def polygon(lon, lat, radius):
    points=[]
    for i in range(36):
        theta=2*math.pi*i/36
        points.extend((lon+radius*math.cos(theta)/(111320*math.cos(math.radians(lat))),
                       lat+radius*math.sin(theta)/111320))
    return points


def fetch(folder, area, retries, request_timeout):
    osm_path=folder/'source.osm.xml'
    record_path=folder/'download.json'
    if osm_path.exists() and record_path.exists():
        rec=json.loads(record_path.read_text(encoding='utf8'))
        if rec['bbox_wgs84'] != area or hashlib.sha256(osm_path.read_bytes()).hexdigest() != rec['sha256']:
            raise ValueError(f'Cached source does not match requested bbox or hash: {folder}')
        return rec
    w,s,e,n=area
    query=f'[out:xml][timeout:120];way["highway"]({s},{w},{n},{e})->.roads;(.roads;>;rel(bw.roads)["type"="restriction"];>;);out meta;'
    (folder/'overpass_query.txt').write_text(query+'\n',encoding='utf8')
    errors=[]
    for round_index in range(retries+1):
        for endpoint in ENDPOINTS:
            print(f'{folder.name}: requesting {endpoint}, round {round_index+1}/{retries+1}',flush=True)
            try:
                req=urllib.request.Request(endpoint,data=urllib.parse.urlencode({'data':query}).encode(),headers=HEADERS)
                with urllib.request.urlopen(req,timeout=request_timeout) as response:
                    raw=response.read()
                tree=ET.fromstring(raw)
                if tree.tag!='osm' or len(tree.findall('way'))<3:
                    raise ValueError('response is not a nonempty OSM road extract')
                temp=osm_path.with_suffix('.tmp')
                temp.write_bytes(raw)
                temp.replace(osm_path)
                rec={'bbox_wgs84':area,'endpoint':endpoint,'sha256':hashlib.sha256(raw).hexdigest(),
                     'retrieved_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'way_count':len(tree.findall('way')),
                     'failed_attempts':errors}
                record_path.write_text(json.dumps(rec,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
                return rec
            except (OSError,ValueError,ET.ParseError) as exc:
                errors.append({'endpoint':endpoint,'error':str(exc)[:500]})
                print(f'{folder.name}: {type(exc).__name__}: {str(exc)[:200]}',flush=True)
                time.sleep(1)
    raise RuntimeError(f'All OSM requests failed for {folder.name}: {errors}')


def net(netconvert, source, output, boundary=None):
    if output.exists():
        return
    temp=output.with_name(output.stem+'.building.net.xml')
    args=[netconvert,'--osm-files',source,'--output-file',temp,'--keep-edges.by-vclass','passenger']
    if boundary is not None:
        args += ['--keep-edges.in-geo-boundary',','.join(f'{v:.8f}' for v in boundary)]
    command(args)
    remove_local_build_comment(temp)
    if len([e for e in ET.parse(temp).getroot().findall('edge') if not e.get('function')])<3:
        raise ValueError(f'Too few road edges: {output}')
    temp.replace(output)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--netconvert',required=True)
    ap.add_argument('--sumo',required=True)
    ap.add_argument('--retries',type=int,default=1)
    ap.add_argument('--request-timeout',type=int,default=60)
    args=ap.parse_args()
    if (OUT/'manifest.json').exists():
        raise SystemExit('Completed data_1_3km already exists; refusing to overwrite')
    OUT.mkdir(exist_ok=True)
    all_rows={s:[json.loads(line) for line in (ROOT/'data'/f'{s}.jsonl').read_text(encoding='utf8').splitlines() if line.strip()] for s in ('train','dev','test')}
    bases=[r for rows in all_rows.values() for r in rows if r['task']=='real_map' and not r['id'].endswith('-circle')]
    completed={}
    failures={}
    for row in bases:
        ident=row['id']; length=SIZES[ident]; folder=OUT/'artifacts'/ident
        folder.mkdir(parents=True,exist_ok=True)
        old=json.loads((ROOT/row['artifacts']['source_metadata']).read_text(encoding='utf8'))
        lon,lat=old['longitude'],old['latitude']
        shutil.copyfile(ROOT/row['artifacts']['geocoder_response'],folder/'nominatim.json')
        area=bbox(lon,lat,length)
        try:
            downloaded=fetch(folder,area,args.retries,args.request_timeout)
            rect=bbox(lon,lat,length/2)
            boundary=[rect[0],rect[1],rect[2],rect[1],rect[2],rect[3],rect[0],rect[3]]
            circle=polygon(lon,lat,length)
            net(args.netconvert,folder/'source.osm.xml',folder/'network.net.xml',boundary)
            net(args.netconvert,folder/'source.osm.xml',folder/'circle.net.xml',circle)
            rect_count=len([e for e in ET.parse(folder/'network.net.xml').getroot().findall('edge') if not e.get('function')])
            circle_count=len([e for e in ET.parse(folder/'circle.net.xml').getroot().findall('edge') if not e.get('function')])
            metadata={**old,'bbox_wgs84':area,'overpass_endpoint':downloaded['endpoint'],
                      'retrieved_utc':downloaded['retrieved_utc'],'osm_sha256':downloaded['sha256'],
                      'osm_ways':downloaded['way_count'],'sumo_edges':rect_count,'circle_sumo_edges':circle_count,
                      'rectangle_side_m':length,'circle_radius_m':length,
                      'netconvert_options':['--keep-edges.by-vclass','passenger','--keep-edges.in-geo-boundary']}
            (folder/'source.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
            for is_circle in (False,True):
                label=ident+('-circle' if is_circle else '')
                previous=next(x for x in all_rows[row['split']] if x['id']==label)
                result=dict(previous)
                result['id']=label+'-1to3km'
                result['artifacts']={'reference_net':rel(folder/('circle.net.xml' if is_circle else 'network.net.xml')),
                    'osm_snapshot':rel(folder/'source.osm.xml'),'geocoder_response':rel(folder/'nominatim.json'),
                    'source_metadata':rel(folder/'source.json')}
                result['expected']={**previous['expected'],'bbox_wgs84':rect,'rectangle_side_m':length,
                                    'boundary_rule':'sumo_geo_polygon_edge_selection','vehicle_class':'passenger'}
                if is_circle:
                    result['expected'].update(bbox_wgs84=area,radius_m=length,circle_polygon_wgs84=circle,
                                              boundary_rule='sumo_36_vertex_polygon_edge_selection')
                    result['instruction']=f'以 WGS84 坐标纬度 {lat:.7f}、经度 {lon:.7f} 为中心，提取半径 {length/1000:g} 公里的机动车路网，按 SUMO 圆形近似边界筛选道路。'
                else:
                    result['instruction']=f'从 OpenStreetMap 提取 {old["query"]} 中心附近，矩形范围经度 {rect[0]} 到 {rect[2]}、纬度 {rect[1]} 到 {rect[3]} 内的机动车路网，按 SUMO 矩形边界筛选道路。'
                completed[label]=result
            print(f'{ident}: completed rectangle {length}m and circle radius {length}m',flush=True)
        except (RuntimeError,ValueError,OSError,subprocess.TimeoutExpired,ET.ParseError) as exc:
            failures[ident]=str(exc)
            print(f'{ident}: FAILED {exc}',flush=True)
    (OUT/'build_status.json').write_text(json.dumps({'completed':list(completed),'failed':failures},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if failures:
        raise SystemExit('Build incomplete; preserved successful extracts and status; rerun to resume')
    for split,rows in all_rows.items():
        updated=[completed[x['id']] if x['task']=='real_map' else x for x in rows]
        (OUT/f'{split}.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in updated),encoding='utf8')
    manifest=json.loads((ROOT/'data/manifest.json').read_text(encoding='utf8'))
    manifest.update(version='0.2.0-pilot-1-3km',created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                    netconvert_version=command([args.netconvert,'--version']).splitlines()[0],
                    sumo_version=command([args.sumo,'--version']).splitlines()[0],
                    real_map_scope={'rectangle_side_m':[1000,2000,3000], 'circle_radius_m':[1000,2000,3000]},
                    parent_version='0.1.1-pilot')
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print('Completed',OUT,flush=True)


if __name__=='__main__': main()
