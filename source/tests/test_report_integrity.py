"""A successful comparison must not silently reuse failed or stale drafts."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('five_report', ROOT / 'scripts/build_five_cave_report.py')
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    drafts = tmp_path / 'drafts'
    folder = drafts / 'case-01'
    folder.mkdir(parents=True)
    source = tmp_path / 'scan.glb'
    source.write_bytes(b'synthetic stand-in source')
    (drafts / 'inputs.private.json').write_text(json.dumps({'case-01': str(source)}))
    module = ROOT / 'src/cavemap/draft.py'
    manifest = {'source_sha256': report.digest(source), 'outputs': {},
                'pipeline_sha256': {'draft.py': report.digest(module)}}
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(report, 'inspect_draft', lambda _: {
        'artifact_integrity': 'matched', 'status': 'draft_requires_review'})
    return drafts, source, manifest


def test_failed_controls_block_report_even_when_hashes_match(inputs, monkeypatch):
    drafts, _, _ = inputs
    monkeypatch.setattr(report, 'inspect_draft', lambda _: {
        'artifact_integrity': 'matched', 'status': 'blocked'})
    with pytest.raises(ValueError, match='control validation failed'):
        report.verify_drafts(drafts, {'case-01'})


def test_source_change_invalidates_reused_draft(inputs):
    drafts, source, _ = inputs
    source.write_bytes(b'different mesh')
    with pytest.raises(ValueError, match='source differs'):
        report.verify_drafts(drafts, {'case-01'})


def test_generation_change_invalidates_reused_draft(inputs):
    drafts, _, manifest = inputs
    manifest['pipeline_sha256']['draft.py'] = '0' * 64
    (drafts / 'case-01/manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='generation module differs'):
        report.verify_drafts(drafts, {'case-01'})
