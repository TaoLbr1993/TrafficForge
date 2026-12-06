"""Expand the existing pilot to 300 cases using real OSM snapshots and new SUMO maps."""
import collections
import datetime as dt
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from build_pilot import ROOT, rel, remove_local_build_comment, run, write_xml
from build_expanded_real import bbox, polygon

SOURCE=ROOT/'data_1_3km'
OUT=ROOT/'data_300_v1'


def artificial(netconvert, split, index):
    group=f'{split}-synthetic-extra-{index:03d}'
    folder=OUT/'artifacts'/group
    folder.mkdir(parents=True,exist_ok=True)
    length={'train':301,'dev':401,'test':501}[split]+index
    lanes=1+(index%3); speed=8+(index%16); tls=(index%4==0)
    arms=['north','south','east']+(['west'] if index%2==0 else [])
    coords={'center':(0,0),'north':(0,length),'south':(0,-length),'east':(length,0),'west':(-length,0)}
    nodes=ET.Element('nodes')
    ET.SubElement(nodes,'node',id='center',x='0',y='0',type='traffic_light' if tls else 'priority')
    for arm in arms:
        x,y=coords[arm]; ET.SubElement(nodes,'node',id=arm,x=str(x),y=str(y))
    edges=ET.Element('edges')
    for arm in arms:
        for start,end in ((arm,'center'),('center',arm)):
            ET.SubElement(edges,'edge',id=f'{start}_to_{end}',**{'from':start,'to':end,'numLanes':str(lanes),'speed':str(speed)})
    nod,edg=folder/'nodes.nod.xml',folder/'edges.edg.xml'
    base,edited,patch=folder/'network.net.xml',folder/'edited.net.xml',folder/'edit.edg.xml'
    write_xml(nod,nodes); write_xml(edg,edges)
    if not base.exists():
        run([netconvert,'--node-files',nod,'--edge-files',edg,'--output-file',base]); remove_local_build_comment(base)
    target='north_to_center'; new_speed=speed+3
    changes=ET.Element('edges'); ET.SubElement(changes,'edge',id=target,speed=str(new_speed)); write_xml(patch,changes)
    if not edited.exists():
        run([netconvert,'--sumo-net-file',base,'--edge-files',patch,'--output-file',edited]); remove_local_build_comment(edited)
    shape='十字路口' if len(arms)==4 else 'T 形路口，朝北、朝南和朝东三条支路'
    light='设置信号灯' if tls else '设置优先通行路口，不设信号灯'
    synthetic={'id':group,'task':'synthetic','split':split,'group_id':group,
      'instruction':f'生成一个{shape}，各方向每条道路为 {lanes} 条车道，限速 {speed} 米/秒，各支路长度 {length} 米，中心{light}。',
      'artifacts':{'reference_net':rel(base),'nodes':rel(nod),'edges':rel(edg)},
      'expected':{'junction':'center','junction_type':'traffic_light' if tls else 'priority','arms':arms,
                  'lanes_per_directed_edge':lanes,'speed_mps':speed,'arm_length_m':length},'quality':'automatic_pilot'}
    edit={'id':group+'-edit','task':'edit','split':split,'group_id':group,
      'instruction':f'将地图中由北向中心路口行驶的道路限速从 {speed} 米/秒改为 {new_speed} 米/秒，其他道路限速不变。',
      'artifacts':{'input_net':rel(base),'reference_net':rel(edited),'patch':rel(patch)},
      'expected':{'target_edge':target,'old_speed_mps':speed,'new_speed_mps':new_speed,'preserve_other_edge_speeds':True},'quality':'automatic_pilot'}
    return synthetic,edit


def build_real(netconvert,row,length,shape,index):
    meta=json.loads((ROOT/row['artifacts']['source_metadata']).read_text(encoding='utf8'))
    lon,lat=meta['longitude'],meta['latitude']
    if (length if shape=='circle' else length/2)>meta['circle_radius_m']:
        raise ValueError('Requested extent exceeds the recorded source snapshot coverage')
    group=row['group_id']; ident=f'{group}-extra-{shape}-{index:02d}'
    folder=OUT/'artifacts'/ident
    folder.mkdir(parents=True,exist_ok=True)
    if shape=='circle':
        boundary=polygon(lon,lat,length)
        target_bbox=bbox(lon,lat,length)
        instruction=f'以 WGS84 坐标纬度 {lat:.7f}、经度 {lon:.7f} 为中心，提取半径 {length/1000:g} 公里的机动车路网，按 SUMO 圆形近似边界筛选道路。'
        rule='sumo_36_vertex_polygon_edge_selection'
    else:
        target_bbox=bbox(lon,lat,length/2)
        w,s,e,n=target_bbox; boundary=[w,s,e,s,e,n,w,n]
        instruction=f'从 OpenStreetMap 提取 {meta["query"]} 中心附近，矩形范围经度 {w} 到 {e}、纬度 {s} 到 {n} 内的机动车路网，按 SUMO 矩形边界筛选道路。'
        rule='sumo_geo_polygon_edge_selection'
    output=folder/'network.net.xml'
    if not output.exists():
        temp=folder/'building.net.xml'
        run([netconvert,'--osm-files',ROOT/row['artifacts']['osm_snapshot'],'--output-file',temp,
             '--keep-edges.by-vclass','passenger','--keep-edges.in-geo-boundary',','.join(f'{v:.8f}' for v in boundary)])
        remove_local_build_comment(temp)
        count=len([e for e in ET.parse(temp).getroot().findall('edge') if not e.get('function')])
        if count<3: raise ValueError(f'Too few edges for {ident}')
        temp.replace(output)
    expected={'place_query':meta['query'],'osm_type':meta['osm_type'],'osm_id':meta['osm_id'],
              'center_wgs84':[lon,lat],'bbox_wgs84':target_bbox,'boundary_rule':rule,'vehicle_class':'passenger'}
    if shape=='circle': expected.update(radius_m=length,circle_polygon_wgs84=boundary)
    else: expected['rectangle_side_m']=length
    result={'id':ident,'task':'real_map','split':row['split'],'group_id':group,'instruction':instruction,
            'artifacts':{**row['artifacts'],'reference_net':rel(output)},'expected':expected,'quality':'automatic_pilot'}
    return result


def main():
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument('--netconvert',required=True); ap.add_argument('--sumo',required=True)
    args=ap.parse_args()
    if (OUT/'manifest.json').exists(): raise SystemExit('Completed output already exists')
    OUT.mkdir(exist_ok=True)
    records={s:[json.loads(x) for x in (SOURCE/f'{s}.jsonl').read_text(encoding='utf8').splitlines() if x.strip()] for s in ('train','dev','test')}
    for split,count in (('train',60),('dev',20),('test',20)):
        for i in range(count):
            records[split].extend(artificial(args.netconvert,split,i))
            if (i+1)%10==0: print(f'{split}: {i+1}/{count} new synthetic/edit pairs',flush=True)
    base=[r for rows in records.values() for r in rows if r['task']=='real_map' and 'radius_m' not in r['expected']]
    for row in base:
        meta=json.loads((ROOT/row['artifacts']['source_metadata']).read_text(encoding='utf8'))
        max_radius=meta['circle_radius_m']
        if max_radius==1000:
            specs=[('bbox',s) for s in range(1100,1900,100)]
        else:
            sizes=[1000,1250,1500,1750] if max_radius==2000 else [1000,1500,2000,2500]
            specs=[(shape,size) for shape in ('bbox','circle') for size in sizes]
        for i,(shape,size) in enumerate(specs):
            records[row['split']].append(build_real(args.netconvert,row,size,shape,i))
            print(f'{row["group_id"]}: {i+1}/8 new real maps',flush=True)
    for split,rows in records.items():
        (OUT/f'{split}.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows),encoding='utf8')
    counts={s:dict(collections.Counter(x['task'] for x in rows)) for s,rows in records.items()}
    assert sum(map(len,records.values()))==300
    manifest={'version':'0.3.0-pilot-300','parent_version':'0.2.0-pilot-1-3km',
              'created_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
              'sumo_version':run([args.sumo,'--version']).stdout.splitlines()[0],
              'netconvert_version':run([args.netconvert,'--version']).stdout.splitlines()[0],
              'counts':counts,'real_map_scope':{'rectangle_side_m':[1000,3000],'circle_radius_m':[1000,3000]},
              'independent_real_locations':6,'label_status':'automatic_pilot',
              'note':'Includes all 52 existing cases. 48 new real cases reuse 6 frozen OSM city snapshots; 100 new synthetic maps yield 200 synthetic/edit cases.',
              'license':'Real map data © OpenStreetMap contributors, ODbL'}
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(manifest,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__': main()
