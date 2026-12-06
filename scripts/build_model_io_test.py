"""Derive an isolated structured-output evaluation pilot from the existing test split."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data_1_3km/test.jsonl'
OUT=ROOT/'model_io_pilot_v1'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    if (OUT/'manifest.json').exists():
        raise SystemExit('Output already exists; refusing to overwrite')
    public=OUT/'public'; private=OUT/'private'
    public.mkdir(parents=True,exist_ok=True); private.mkdir(parents=True,exist_ok=True)
    rows=[json.loads(x) for x in SOURCE.read_text(encoding='utf8').splitlines() if x.strip()]
    requests=[]; labels=[]
    for row in rows:
        ident=row['id']; task=row['task']; expect=row['expected']
        req={'id':ident,'instruction':row['instruction'],'input_files':[]}
        if task=='synthetic':
            arms=expect['arms']
            target={'task':'generate_synthetic_map','network':{'type':'intersection',
                    'shape':'cross' if len(arms)==4 else 't_junction','arms':arms,
                    'traffic_control':expect['junction_type']},
                    'roads':{'direction':'bidirectional','lanes_per_direction':expect['lanes_per_directed_edge'],
                             'speed_limit_mps':expect['speed_mps'],'arm_length_m':expect['arm_length_m']},
                    'output_format':'sumo_net'}
        elif task=='real_map':
            if 'radius_m' in expect:
                lon,lat=expect['center_wgs84']
                location={'type':'coordinates','latitude':lat,'longitude':lon}
                region={'type':'circle','radius_m':expect['radius_m'],
                        'boundary_rule':'sumo_36_vertex_polygon_edge_selection'}
            else:
                west,south,east,north=expect['bbox_wgs84']
                location={'type':'place_name','query':expect['place_query']}
                region={'type':'bbox','west':west,'south':south,'east':east,'north':north,
                        'boundary_rule':'sumo_geo_polygon_edge_selection'}
            target={'task':'retrieve_real_map','location':location,'region':region,
                    'road_filter':{'vehicle_class':expect['vehicle_class']},'output_format':'sumo_net'}
        elif task=='edit':
            source=row['artifacts']['input_net']
            req['input_files']=[{'role':'input_map','path':source,'sha256':digest(ROOT/source)}]
            target={'task':'edit_map','input_map':source,'operations':[{'operation':'set_speed_limit',
                    'target':{'type':'edge_id','value':expect['target_edge']},
                    'value':expect['new_speed_mps'],'unit':'m/s'}],
                    'constraints':{'preserve_other_edge_speeds':True},'output_format':'sumo_net'}
        else:
            raise ValueError(task)
        requests.append(req)
        labels.append({'id':ident,'task_family':task,'group_id':row['group_id'],
                       'target_json':target,'reference_artifacts':row['artifacts'],
                       'expected':expect,'label_origin':'derived_from_existing_automatic_pilot'})
    for path,data in ((public/'test.jsonl',requests),(private/'test_labels.jsonl',labels)):
        path.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in data),encoding='utf8')
    manifest={'version':'model-io-pilot-v1','source_dataset':'data_1_3km/test.jsonl',
              'source_sha256':digest(SOURCE),'cases':len(rows),
              'counts':{t:sum(r['task']==t for r in rows) for t in ('synthetic','real_map','edit')},
              'public_sha256':digest(public/'test.jsonl'),'private_sha256':digest(private/'test_labels.jsonl'),
              'model_input_excludes':['expected','reference_net','osm_snapshot','patch','target_json'],
              'note':'Derived held-out split; already exposed in earlier baseline experiments, not fresh blind test.'}
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(manifest,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
