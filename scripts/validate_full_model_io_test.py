"""Validate full structured-output pilot, provenance and split separation."""
import collections
import argparse
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'model_io_full_v1'


def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p): return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s.strip()]


def main():
    global OUT
    parser=argparse.ArgumentParser()
    parser.add_argument('--dataset',type=Path,default=OUT)
    args=parser.parse_args()
    OUT=args.dataset.resolve()
    if not OUT.is_relative_to(ROOT.resolve()):
        raise ValueError('Dataset must remain in workspace')
    manifest=json.loads((OUT/'manifest.json').read_text(encoding='utf8'))
    schema=json.loads((OUT/'public/output.schema.json').read_text(encoding='utf8'))
    Draft202012Validator.check_schema(schema)
    validator=Draft202012Validator(schema)
    assert sha(OUT/'public/output.schema.json')==manifest['schema_sha256']
    all_public=[]; all_private=[]; seen=set(); groups={}; counts=collections.Counter()
    for split,meta in manifest['splits'].items():
        source=ROOT/manifest['source_dataset']/f'{split}.jsonl'
        public=OUT/f'public/{split}.jsonl'; private=OUT/f'private/{split}_labels.jsonl'
        assert sha(source)==meta['source_sha256'] and sha(public)==meta['public_sha256'] and sha(private)==meta['private_sha256']
        src={r['id']:r for r in load(source)}
        requests=load(public); labels=load(private); private_by_id={r['id']:r for r in labels}
        assert len(src)==len(requests)==len(labels)==meta['count']
        assert set(src)=={r['id'] for r in requests}==set(private_by_id)
        for req in requests:
            ident=req['id']; origin=src[ident]; label=private_by_id[ident]
            assert ident not in seen; seen.add(ident)
            assert set(req)=={'id','instruction','input_files','source_split'}
            assert req['source_split']==label['source_split']==origin['split']==split
            assert req['instruction']==origin['instruction']
            assert label['expected']==origin['expected'] and label['reference_artifacts']==origin['artifacts']
            assert label['task_family']==origin['task'] and label['group_id']==origin['group_id']
            assert groups.setdefault(label['group_id'],split)==split
            validator.validate(label['target_json'])
            plan=label['target_json']; expected=origin['expected']
            assert plan['output_format']=='sumo_net'
            if origin['task']=='synthetic':
                assert plan['task']=='generate_synthetic_map'
                assert set(plan['network']['arms'])==set(expected['arms'])
                assert plan['network']['shape']==('cross' if len(expected['arms'])==4 else 't_junction')
                assert plan['network']['traffic_control']==expected['junction_type']
                assert plan['roads']['lanes_per_direction']==expected['lanes_per_directed_edge']
                assert plan['roads']['speed_limit_mps']==expected['speed_mps']
                assert plan['roads']['arm_length_m']==expected['arm_length_m']
            elif origin['task']=='real_map':
                assert plan['task']=='retrieve_real_map' and plan['road_filter']['vehicle_class']==expected['vehicle_class']
                assert plan['region']['boundary_rule']==expected['boundary_rule']
                if 'radius_m' in expected:
                    assert plan['region']['type']=='circle' and plan['region']['radius_m']==expected['radius_m']
                    assert [plan['location']['longitude'],plan['location']['latitude']]==expected['center_wgs84']
                else:
                    assert plan['region']['type']=='bbox' and plan['location']['query']==expected['place_query']
                    assert [plan['region'][key] for key in ('west','south','east','north')]==expected['bbox_wgs84']
            else:
                assert plan['task']=='edit_map' and plan['input_map']==origin['artifacts']['input_net']
                assert len(plan['operations'])==1
                op=plan['operations'][0]
                assert op['target']['value']==expected['target_edge'] and op['value']==expected['new_speed_mps']
                assert op['unit']=='m/s' and plan['constraints']['preserve_other_edge_speeds'] is True
            for item in req['input_files']:
                assert set(item)=={'role','path','sha256'} and item['role']=='input_map'
                assert item['path']==origin['artifacts']['input_net'] and sha(ROOT/item['path'])==item['sha256']
            assert len(req['input_files'])==(1 if origin['task']=='edit' else 0)
            counts[origin['task']]+=1
        all_public.extend(requests); all_private.extend(labels)
    assert len(seen)==manifest['cases'] and dict(counts)==manifest['counts']
    assert load(OUT/'public/all.jsonl')==all_public and load(OUT/'private/all_labels.jsonl')==all_private
    assert sha(OUT/'public/all.jsonl')==manifest['all_public_sha256']
    assert sha(OUT/'private/all_labels.jsonl')==manifest['all_private_sha256']
    print(f'Validated {len(seen)} cases, {len(groups)} source groups, schema, hashes and public/label separation.')


if __name__=='__main__': main()
