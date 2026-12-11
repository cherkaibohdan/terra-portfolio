"""Offline review metadata, active-content rejection, and decision semantics."""
import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from cavemap.draft_review import _REVIEW_LOGIC, write_review_html

SVG = '''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" width="800" height="500" viewBox="0 0 800 500">
<title>Anonymous scan draft</title>
<g id="walls" inkscape:groupmode="layer" inkscape:label="walls" transform="translate(30,200) scale(28,-28)"><path d="M 0,0 L 4,0 L 4,2"/></g>
<g id="floor-change" inkscape:groupmode="layer" inkscape:label="floor-change"><g id="floor-change-abc" data-review-status="candidate"><path d="M 0,0 L 2,2"/><path d="M 1,1 L 1.1,1.2"/></g></g>
<g id="breakdown" inkscape:groupmode="layer" inkscape:label="breakdown"><g id="breakdown-def" data-review-status="candidate"><path d="M 4,0 L 5,1 L 4,1 Z"/></g></g>
<g id="profile"><path d="M 0,200 L 200,300"/></g><g id="sections"><path d="M 0,400 L 50,400 L 50,430 Z"/></g>
</svg>'''


def inputs():
    features = {'schema': 'terra-candidates-1', 'features': [
        {'id': 'floor-change-abc', 'kind': 'floor-change', 'points': np.array([[0., 0.], [2., 2.]]), 'evidence': {'private_note': 'private-name-not-for-ui'}},
        {'id': 'breakdown-def', 'kind': 'breakdown', 'points': [[4, 0], [5, 1], [4, 1]]},
    ]}
    manifest = {'source_sha256': 'a' * 64, 'config': {'cell': 0.1, 'seed': 2, 'scale_confirmed': False},
                'source_path': '/private/cave-name.glb', 'source_name': 'sensitive-cave-name',
                'warnings': ['private source filename'], 'transform': {'private_world_coordinates': [123, 456]}}
    return features, manifest


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.scripts = []
        self.tags = []
        self.current_script = None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == 'script':
            self.current_script = {'attrs': attrs, 'text': ''}

    def handle_data(self, data):
        if self.current_script is not None:
            self.current_script['text'] += data

    def handle_endtag(self, tag):
        if tag == 'script':
            self.scripts.append(self.current_script)
            self.current_script = None


def page(tmp_path, svg=SVG, features=None, manifest=None):
    default_features, default_manifest = inputs()
    destination = tmp_path / 'review.html'
    write_review_html(destination, svg, default_features if features is None else features,
                      default_manifest if manifest is None else manifest)
    html = destination.read_text()
    parsed = Page(html)
    data = json.loads(next(s['text'] for s in parsed.scripts if s['attrs'].get('id') == 'review-data'))
    return html, parsed, data


def test_geometry_layers_scale_and_identifiers_embedded_without_changes(tmp_path):
    html, parsed, data = page(tmp_path)
    embedded = base64.b64decode(data['svg_base64']).decode()
    assert embedded == SVG
    root = ET.fromstring(embedded)
    assert root.attrib['viewBox'] == '0 0 800 500'
    ids = {n.get('id') for n in root.iter() if n.get('id')}
    assert {'walls', 'profile', 'sections', 'floor-change-abc', 'breakdown-def'} <= ids
    assert data['draft_sha256'] == hashlib.sha256(SVG.encode()).hexdigest()
    assert data['source_sha256'] == 'a' * 64
    assert data['config'] == inputs()[1]['config']
    assert len(data['features_sha256']) == len(data['config_sha256']) == 64


def test_manifest_and_feature_private_fields_are_not_embedded(tmp_path):
    html, _, data = page(tmp_path)
    for text in ('/private/cave-name.glb', 'sensitive-cave-name', 'private source filename',
                 'private_world_coordinates', 'private-name-not-for-ui'):
        assert text not in html
    assert data['features'] == [{'id': 'floor-change-abc', 'kind': 'floor-change'},
                                {'id': 'breakdown-def', 'kind': 'breakdown'}]


def test_dynamic_strings_cannot_end_script_or_inject_elements(tmp_path):
    features, manifest = inputs()
    payload = '</script><img src=x onerror=alert(1)><script>\u2028&'
    features['features'][0]['kind'] = payload
    manifest['config']['note'] = payload
    html, parsed, data = page(tmp_path, features=features, manifest=manifest)
    assert len(parsed.scripts) == 2
    assert not any(tag == 'img' for tag, _ in parsed.tags)
    assert data['config']['note'] == payload
    assert data['features'][0]['kind'] == payload
    assert '\\u003c/script\\u003e' in html
    assert payload not in html


@pytest.mark.parametrize('bad', [
    '<script>alert(1)</script>', '<foreignObject><div>unsafe</div></foreignObject>',
    '<image href="https://example.com/private.svg"/>', '<style>@import "https://example.com/x";</style>',
    '<path d="M0,0L1,1" onload="alert(1)"/>', '<path style="fill:url(https://example.com/x)"/>',
    '<path fill="url(https://example.com/x)"/>', '<a href="https://example.com"><path/></a>',
    '<g xml:base="https://example.com/"><path fill="url(#paint)"/></g>',
])
def test_active_or_remote_svg_content_is_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        page(tmp_path, SVG.replace('</svg>', bad + '</svg>'))


def test_svg_document_entities_are_rejected(tmp_path):
    with pytest.raises(ValueError, match='entities'):
        page(tmp_path, '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///private/data">]>' + SVG)


def test_candidate_must_be_complete_group_not_single_path(tmp_path):
    features, _ = inputs()
    changed = SVG.replace('<g id="breakdown-def" data-review-status="candidate"><path d="M 4,0 L 5,1 L 4,1 Z"/></g>',
                          '<path id="breakdown-def" d="M 4,0 L 5,1 L 4,1 Z"/>')
    with pytest.raises(ValueError, match='complete SVG group'):
        page(tmp_path, changed, features=features)


def test_missing_duplicate_and_nested_candidate_ids_rejected(tmp_path):
    features, _ = inputs()
    features['features'].append(dict(features['features'][0]))
    with pytest.raises(ValueError, match='unique'):
        page(tmp_path, features=features)
    with pytest.raises(ValueError, match='unique'):
        page(tmp_path, SVG.replace('</svg>', '<g id="walls"/></svg>'))
    with pytest.raises(ValueError, match='complete SVG group'):
        page(tmp_path, SVG.replace('id="breakdown-def"', 'id="missing"'))
    nested = SVG.replace('<g id="breakdown-def" data-review-status="candidate">', '<g id="breakdown-def" data-review-status="candidate"><g id="nested">').replace('M 4,0 L 5,1 L 4,1 Z"/></g>', 'M 4,0 L 5,1 L 4,1 Z"/></g></g>')
    features, _ = inputs()
    features['features'].append({'id': 'nested', 'kind': 'breakdown'})
    with pytest.raises(ValueError, match='contain other candidates'):
        page(tmp_path, nested, features=features)


def test_traceability_is_required_and_nan_config_is_rejected(tmp_path):
    _, manifest = inputs()
    manifest['source_sha256'] = 'not-a-hash'
    with pytest.raises(ValueError, match='SHA-256'):
        page(tmp_path, manifest=manifest)
    _, manifest = inputs()
    manifest['config']['cell'] = float('nan')
    with pytest.raises(ValueError):
        page(tmp_path, manifest=manifest)


def test_page_has_no_remote_resources_and_only_explicit_save_controls(tmp_path):
    html, parsed, _ = page(tmp_path)
    assert not any('src' in attrs or 'href' in attrs for _, attrs in parsed.tags)
    csp = next(a['content'] for t, a in parsed.tags if t == 'meta' and a.get('http-equiv') == 'Content-Security-Policy')
    assert "connect-src 'none'" in csp
    ids = {attrs['id'] for _, attrs in parsed.tags if 'id' in attrs}
    assert {'save-json', 'export-svg', 'load-json', 'review-file', 'kind', 'status-filter'} <= ids
    script = parsed.scripts[1]['text']
    assert 'fetch(' not in script and 'XMLHttpRequest' not in script
    assert 'localStorage' not in script and 'sessionStorage' not in script
    assert "$('save-json').addEventListener('click'" in script
    assert "$('export-svg').addEventListener('click'" in script
    assert 'not validate its accuracy' in html


def test_empty_candidate_page_keeps_map_and_traceability(tmp_path):
    html, _, data = page(tmp_path, features={'features': []})
    assert data['features'] == []
    assert base64.b64decode(data['svg_base64']).decode() == SVG
    assert 'No plan candidates' in html


def run_logic(tmp_path, data, program):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node unavailable: browser-independent JS semantics not executed')
    path = tmp_path / 'logic.cjs'
    path.write_text('const assert=require("node:assert/strict");\nconst DATA=' + json.dumps(data) + ';\n' + _REVIEW_LOGIC + '\n' + program)
    result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_actual_js_review_round_trip_and_rejection_decisions(tmp_path):
    _, _, data = page(tmp_path)
    run_logic(tmp_path, data, '''
const states={'floor-change-abc':'accepted','breakdown-def':'rejected'};
const dates={'floor-change-abc':'2026-09-23T10:00:00Z','breakdown-def':null};
const review=makeReview(states,dates,'2026-09-23T09:00:00Z','2026-09-23T10:01:00Z');
assert.equal(review.complete,true);
assert.equal(review.source_sha256,DATA.source_sha256);
assert.deepEqual(review.config,DATA.config);
assert.deepEqual(rejectedIds(states),['breakdown-def']);
const loaded=validateReview(JSON.parse(JSON.stringify(review)));
assert.equal(loaded.decisions['floor-change-abc'],'accepted');
assert.equal(loaded.decisions['breakdown-def'],'rejected');
states['breakdown-def']='unreviewed';
assert.equal(makeReview(states,dates,'start','now').complete,false);
assert.deepEqual(rejectedIds(states),[]);
''')


def test_actual_js_import_rejects_stale_hashes_ids_status_and_config(tmp_path):
    _, _, data = page(tmp_path)
    run_logic(tmp_path, data, '''
const states={'floor-change-abc':'unreviewed','breakdown-def':'rejected'};
const original=makeReview(states,{},'2026-09-23T09:00:00Z','2026-09-23T10:01:00Z');
for (const key of ['source_sha256','draft_sha256','features_sha256','config_sha256']) {
 const bad=structuredClone(original);bad[key]='b'.repeat(64);assert.throws(()=>validateReview(bad),/does not match/);
}
let bad=structuredClone(original);bad.config.cell=10;assert.throws(()=>validateReview(bad),/configuration/);
bad=structuredClone(original);bad.features[0].status='certified';assert.throws(()=>validateReview(bad),/invalid/);
bad=structuredClone(original);bad.features[0].id='unknown';assert.throws(()=>validateReview(bad),/invalid/);
bad=structuredClone(original);bad.features[1]=bad.features[0];assert.throws(()=>validateReview(bad),/duplicate/);
bad=structuredClone(original);bad.features[0].kind='invented';assert.throws(()=>validateReview(bad),/invalid/);
bad=structuredClone(original);bad.features[0].changed_at='<script>';assert.throws(()=>validateReview(bad),/timestamp/);
bad=structuredClone(original);bad.features.pop();assert.throws(()=>validateReview(bad),/different feature/);
''')


def test_complete_generated_browser_script_parses(tmp_path):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node unavailable for JavaScript syntax check')
    _, parsed, _ = page(tmp_path)
    path = tmp_path / 'review-browser.js'
    path.write_text(parsed.scripts[1]['text'])
    result = subprocess.run([node, '--check', str(path)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
