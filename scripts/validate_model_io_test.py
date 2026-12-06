"""Validate the structured-output pilot and ensure labels do not enter public requests."""
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'model_io_pilot_v1'


def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def rows(p): return [json.loads(x) for x in p.read_text(encoding='utf8').splitlines() if x.strip()]


def main():
    manifest=json.loads((OUT/'manifest.json').read_text(encoding='utf8'))
    public=rows(OUT/'public/test.jsonl'); private=rows(OUT/'private/test_labels.jsonl')
    source=rows(ROOT/manifest['source_dataset'])
    schema=json.loads((OUT/'public/output.schema.json').read_text(encoding='utf8'))
    Draft202012Validator.check_schema(schema)
    validator=Draft202012Validator(schema)
    assert digest(ROOT/manifest['source_dataset'])==manifest['source_sha256']
    assert digest(OUT/'public/test.jsonl')==manifest['public_sha256']
    assert digest(OUT/'private/test_labels.jsonl')==manifest['private_sha256']
    assert len(public)==len(private)==len(source)==manifest['cases']
    assert len({x['id'] for x in public})==len(public)
    src={x['id']:x for x in source}; labels={x['id']:x for x in private}
    assert set(src)==set(labels)=={x['id'] for x in public}
    for item in public:
        assert set(item)=={'id','instruction','input_files'}
        original=src[item['id']]; label=labels[item['id']]
        assert item['instruction']==original['instruction']
        assert label['expected']==original['expected'] and label['reference_artifacts']==original['artifacts']
        validator.validate(label['target_json'])
        for file in item['input_files']:
            assert set(file)=={'role','path','sha256'} and file['role']=='input_map'
            assert file['path']==original['artifacts']['input_net']
            assert digest(ROOT/file['path'])==file['sha256']
        assert len(item['input_files'])==(1 if original['task']=='edit' else 0)
    print(f"Validated {len(public)} cases, source hashes, schema, input files and public/label separation.")


if __name__=='__main__': main()
