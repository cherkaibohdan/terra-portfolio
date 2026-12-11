"""CLI lifecycle tests against genuine, hashed mesh-draft artifacts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest
import trimesh

from cavemap.draft import DraftConfig, build_mesh_draft
from cavemap.validation import inspect_draft

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/export_reviewed_map.py'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope='module')
def generated_draft(tmp_path_factory):
    """Exercise real production generation and integrity inspection, without mocks."""
    directory = tmp_path_factory.mktemp('review-export-source')
    source = directory / 'analytic-room.obj'
    mesh = trimesh.creation.box(extents=[4., 3., 2.])
    source.write_text(trimesh.exchange.obj.export_obj(mesh))
    draft = directory / 'draft'
    build_mesh_draft(source, draft, DraftConfig(max_samples=5000, cell=.25, section_count=1))
    integrity = inspect_draft(draft)
    assert integrity['artifact_integrity'] == 'matched'
    assert integrity['status'] == 'draft_requires_review'
    html = (draft / 'review.html').read_text()
    data = json.loads(re.search(r'<script id="review-data"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert data['plan']['enabled']
    return draft, data


def review_document(data):
    x0, y0, x1, y1 = data['plan']['bounds']
    base = {'kind': 'flow', 'x': (x0+x1)/2, 'y': (y0+y1)/2, 'rotation': 30., 'size': .6,
            'text': '', 'provenance': 'manual', 'created_at': '2026-09-28T12:00:00Z',
            'changed_at': '2026-09-28T12:00:00Z'}
    review = {key: deepcopy(data[key]) for key in ('source_sha256','draft_sha256','features_sha256','config_sha256','config')}
    review.update(schema='terra-review-2', complete=True, status_definition='FORGED approval',
                  features=[dict(f, status='accepted', changed_at=None) for f in data['features']],
                  annotations=[dict(base, id='manual-accepted', status='accepted'),
                               dict(base, id='manual-unreviewed', status='unreviewed'),
                               dict(base, id='manual-rejected', status='rejected')])
    return review


def run_cli(draft, review, output, tmp_path, *options):
    review_path = tmp_path / 'input-review.json'
    review_path.write_text(json.dumps(review, allow_nan=False))
    return subprocess.run([sys.executable, str(SCRIPT), str(draft), str(review_path), str(output), *options],
                          capture_output=True, text=True, timeout=30)


def test_native_export_is_bound_and_all_native_files_are_hashed(generated_draft, tmp_path):
    draft, data = generated_draft
    output = tmp_path / 'native'
    run = run_cli(draft, review_document(data), output, tmp_path, '--therion')
    assert run.returncode == 0, run.stderr
    manifest = json.loads((output / 'manifest.json').read_text())
    native = json.loads((output / 'therion-report.json').read_text())
    assert manifest['native_cartography'] == native
    assert native['source_sha256'] == data['source_sha256']
    assert native['counts']['rejected_manual'] == 1
    assert native['stations_created'] == 0
    assert native['sections_sha256'] == digest(draft/'sections.json')
    assert {view['kind'] for view in native['auxiliary_views']} == {'section', 'profile'}
    assert 'profile' not in native['excluded_svg_layers']
    assert 'sections' not in native['excluded_svg_layers']
    assert manifest['navigation'] == 'not_validated'
    names = ['reviewed.svg', 'review.json', 'reviewed.th2', 'therion-report.json', 'thconfig']
    assert manifest['outputs'] == {name: digest(output/name) for name in names}
    assert 'source reviewed.th2' in (output / 'thconfig').read_text()
    assert 'FORGED approval' not in (output / 'reviewed.th2').read_text()


def test_unsupported_native_label_blocks_the_entire_export(generated_draft, tmp_path):
    draft, data = generated_draft
    review = review_document(data)
    review['annotations'][0].update(kind='label', text='<br>literal text')
    output = tmp_path / 'native-unsupported'
    run = run_cli(draft, review, output, tmp_path, '--therion')
    assert run.returncode == 2
    assert 'unsupported literal text' in run.stderr
    assert not output.exists()


def test_real_therion_compiles_cli_output_when_configured(generated_draft, tmp_path):
    import os
    executable = os.environ.get('THERION_EXECUTABLE')
    if not executable:
        pytest.skip('Set THERION_EXECUTABLE and provide MetaPost/pdfTeX on PATH for native rendering')
    draft, data = generated_draft
    output = tmp_path / 'native-compiled'
    run = run_cli(draft, review_document(data), output, tmp_path, '--therion')
    assert run.returncode == 0, run.stderr
    compiled = subprocess.run([executable, 'thconfig'], cwd=output, capture_output=True, text=True, timeout=45)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    svg = output / 'reviewed-native.svg'
    assert svg.stat().st_size > 1000
    assert ET.parse(svg).getroot().tag == '{http://www.w3.org/2000/svg}svg'
    # Native serialization/rendering success must never promote field status.
    assert json.loads((output / 'manifest.json').read_text())['navigation'] == 'not_validated'


def test_cli_writes_canonical_review_and_retains_rejected_provenance(generated_draft, tmp_path):
    draft, data = generated_draft
    source_before = {p.name: digest(p) for p in draft.iterdir() if p.is_file()}
    output = tmp_path / 'reviewed'
    run = run_cli(draft, review_document(data), output, tmp_path)
    assert run.returncode == 0, run.stderr
    report = json.loads(run.stdout)
    assert report == json.loads((output / 'manifest.json').read_text())
    assert report['status'] == 'cartographic_review_export'
    assert report['navigation'] == 'not_validated'
    assert report['independent_survey_accuracy'] == 'unvalidated'
    assert report['source_manifest_sha256'] == digest(draft / 'manifest.json')
    assert report['outputs'] == {name: digest(output/name) for name in ('reviewed.svg', 'review.json')}
    saved = json.loads((output / 'review.json').read_text())
    svg = ET.fromstring((output / 'reviewed.svg').read_text())
    embedded = json.loads(svg.find('{http://www.w3.org/2000/svg}metadata').text)
    # Trust neither an incoming complete flag nor a caller's claimed definition.
    assert saved == embedded
    assert saved['complete'] is False
    assert saved['status_definition'] != 'FORGED approval'
    annotations = {a['id']: a for a in saved['annotations']}
    assert annotations['manual-rejected']['status'] == 'rejected'
    assert annotations['manual-rejected']['provenance'] == 'manual'
    ids = {node.get('id'): node for node in svg.iter() if node.get('id')}
    assert 'manual-rejected' not in ids
    assert ids['manual-accepted'].get('data-review-status') == 'accepted'
    assert ids['manual-unreviewed'].get('data-review-status') == 'unreviewed'
    assert ids['terra-manual-annotations'].get('data-rejected-count') == '1'
    assert {p.name: digest(p) for p in draft.iterdir() if p.is_file()} == source_before


def test_cli_recomputes_complete_true_when_all_decisions_are_made(generated_draft, tmp_path):
    draft, data = generated_draft
    review = review_document(data)
    review['complete'] = False
    review['annotations'][1]['status'] = 'accepted'
    output = tmp_path / 'complete'
    run = run_cli(draft, review, output, tmp_path)
    assert run.returncode == 0, run.stderr
    assert json.loads((output / 'review.json').read_text())['complete'] is True


@pytest.mark.parametrize('binding', ['source_sha256', 'draft_sha256', 'features_sha256', 'config_sha256'])
def test_stale_review_binding_creates_no_output(generated_draft, tmp_path, binding):
    draft, data = generated_draft
    review = review_document(data)
    review[binding] = '0' * 64
    output = tmp_path / 'stale'
    run = run_cli(draft, review, output, tmp_path)
    assert run.returncode == 2
    assert 'does not match' in run.stderr
    assert not output.exists()


@pytest.mark.parametrize('artifact', ['draft.svg', 'features.json', 'sections.json', 'review.html'])
def test_tampered_artifact_blocks_export_before_creation(generated_draft, tmp_path, artifact):
    original, data = generated_draft
    draft = tmp_path / 'tampered-draft'
    shutil.copytree(original, draft)
    with (draft/artifact).open('a') as stream:
        stream.write('\nTAMPERED\n')
    assert inspect_draft(draft)['status'] == 'blocked'
    output = tmp_path / 'blocked'
    run = run_cli(draft, review_document(data), output, tmp_path)
    assert run.returncode == 2
    assert 'integrity' in run.stderr
    assert not output.exists()


def test_existing_output_and_contents_are_preserved(generated_draft, tmp_path):
    draft, data = generated_draft
    output = tmp_path / 'existing'
    output.mkdir()
    sentinel = output / 'reviewed.svg'
    sentinel.write_bytes(b'previous human edits\n')
    run = run_cli(draft, review_document(data), output, tmp_path)
    assert run.returncode == 2
    assert 'new output directory' in run.stderr
    assert sentinel.read_bytes() == b'previous human edits\n'
    assert list(output.iterdir()) == [sentinel]


def test_invalid_manual_geometry_creates_no_output(generated_draft, tmp_path):
    draft, data = generated_draft
    review = review_document(data)
    review['annotations'][-1]['x'] = data['plan']['bounds'][2] + 100
    output = tmp_path / 'invalid-manual'
    run = run_cli(draft, review, output, tmp_path)
    assert run.returncode == 2
    assert 'outside this plan' in run.stderr
    assert not output.exists()
