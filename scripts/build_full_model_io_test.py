"""Derive a full 52-case structured-output pilot while retaining source splits."""
import collections
import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import build_model_io_test as pilot

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'model_io_full_v1'
SPLITS=('train','dev','test')


def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s.strip()]
def write(p, rows): p.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf8')


def main():
    global OUT
    parser=argparse.ArgumentParser()
    parser.add_argument('--source-dir',type=Path,default=ROOT/'data_1_3km')
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    source_dir=args.source_dir.resolve()
    OUT=args.out.resolve()
    if not source_dir.is_relative_to(ROOT.resolve()) or not OUT.is_relative_to(ROOT.resolve()):
        raise ValueError('Dataset and output must be within the workspace')
    if OUT.exists():
        raise SystemExit(f'{OUT} already exists; refusing to overwrite')
    public=OUT/'public'; private=OUT/'private'
    public.mkdir(parents=True); private.mkdir()
    all_public=[]; all_private=[]; summaries={}
    with tempfile.TemporaryDirectory(prefix='model_io_build_',dir=ROOT) as temp:
        if not Path(temp).resolve().is_relative_to(ROOT.resolve()):
            raise ValueError('Temporary build directory escaped workspace')
        for split in SPLITS:
            pilot.SOURCE=source_dir/f'{split}.jsonl'
            pilot.OUT=Path(temp)/split
            pilot.main()
            public_rows=read(pilot.OUT/'public/test.jsonl')
            private_rows=read(pilot.OUT/'private/test_labels.jsonl')
            for row in public_rows: row['source_split']=split
            for row in private_rows: row['source_split']=split
            write(public/f'{split}.jsonl',public_rows)
            write(private/f'{split}_labels.jsonl',private_rows)
            all_public.extend(public_rows); all_private.extend(private_rows)
            summaries[split]={'count':len(public_rows),'source_sha256':digest(pilot.SOURCE),
                              'public_sha256':digest(public/f'{split}.jsonl'),
                              'private_sha256':digest(private/f'{split}_labels.jsonl')}
    if len({r['id'] for r in all_public}) != len(all_public):
        raise ValueError('Duplicate IDs across splits')
    write(public/'all.jsonl',all_public); write(private/'all_labels.jsonl',all_private)
    shutil.copyfile(ROOT/'model_io_pilot_v1/public/output.schema.json',public/'output.schema.json')
    spec=(ROOT/'model_io_pilot_v1/MODEL_DATA_SPEC.md').read_text(encoding='utf8')
    spec=spec.replace('model_io_pilot_v1/',OUT.relative_to(ROOT).as_posix()+'/').replace('public/test.jsonl','public/{train,dev,test}.jsonl 或 public/all.jsonl').replace('private/test_labels.jsonl','private/{train,dev,test}_labels.jsonl 或 private/all_labels.jsonl')
    spec=spec.replace('"query":"Berlin, Germany"},"region":{"type":"circle","radius_m":1000', '"query":"Example City, Example Country"},"region":{"type":"circle","radius_m":1500')
    spec=spec.replace('本包仅有测试试制样本和从既有标签派生的参考计划，不是训练集。','本包将原 train、dev、test 全部作为诊断测试材料，不是新的 SFT 训练集。将来若要微调，必须隔离最终测试地点及底图，不能将本包全量评测称为未见样本泛化测试。')
    (OUT/'MODEL_DATA_SPEC.md').write_text(spec,encoding='utf8')
    counts=dict(collections.Counter(r['task_family'] for r in all_private))
    manifest={'version':'model-io-full-pilot-v1','source_dataset':source_dir.relative_to(ROOT).as_posix(),
              'counts':counts,'cases':len(all_public),'splits':summaries,
              'all_public_sha256':digest(public/'all.jsonl'),'all_private_sha256':digest(private/'all_labels.jsonl'),
              'schema_sha256':digest(public/'output.schema.json'),
              'note':'All original train/dev/test splits reused as diagnostic test cases, not a new independent holdout.'}
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(manifest,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
