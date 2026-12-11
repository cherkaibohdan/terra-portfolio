import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import trimesh

from cavemap.draft import DraftConfig, build_mesh_draft


def test_closed_room_end_to_end_has_editable_layers_and_honest_evidence(tmp_path):
    mesh = trimesh.creation.box(extents=[6, 4, 3])
    source = tmp_path / 'input.obj'
    source.write_text(trimesh.exchange.obj.export_obj(mesh))
    out = tmp_path / 'out'
    report = build_mesh_draft(source, out, DraftConfig(max_samples=40000))
    assert report['closed_section_count'] == 3
    assert report['candidates']['breakdown'] == 0
    assert report['candidates']['rubble'] == 0
    assert report['evidence']['independent_survey_accuracy'] == 'unvalidated'
    assert not report['evidence']['physical_scale_verified']
    assert all((out / name).is_file() for name in report['outputs'])
    tree = ET.parse(out / 'draft.svg')
    ink = 'http://www.inkscape.org/namespaces/inkscape'
    layers = {node.get('id') for node in tree.iter() if node.get(f'{{{ink}}}groupmode') == 'layer'}
    assert {'walls', 'breakdown', 'rubble', 'floor-change', 'ceiling-change',
            'slope', 'sediment', 'sections', 'profile', 'annotations'} <= layers
    svg = (out / 'draft.svg').read_text()
    assert 'unverified' in svg and 'CANDIDATE DRAFT' in svg
    assert 'input.obj' not in svg
    data = json.loads((out / 'sections.json').read_text())
    assert all(s['area'] == pytest.approx(12) for s in data['sections'])


def test_bad_configuration_does_not_create_output(tmp_path):
    for config in (DraftConfig(cell=0), DraftConfig(unit_scale=float('nan')),
                   DraftConfig(section_count=100), DraftConfig(max_samples=0)):
        with pytest.raises(ValueError):
            build_mesh_draft(tmp_path / 'missing.glb', tmp_path / 'out', config)
        assert not (tmp_path / 'out').exists()


def test_model_scale_is_explicit_and_sections_scale_consistently(tmp_path):
    source = tmp_path / 'cube.obj'
    source.write_text(trimesh.exchange.obj.export_obj(trimesh.creation.box(extents=[2, 1, 1])))
    r = build_mesh_draft(source, tmp_path / 'out', DraftConfig(unit_scale=2, max_samples=30000))
    sections = json.loads((tmp_path / 'out/sections.json').read_text())['sections']
    assert all(s['area'] == pytest.approx(4) for s in sections)
    assert r['transform']['unit_scale'] == 2


def test_registration_preserves_target_frame_and_does_not_fit_check_points(tmp_path):
    source = tmp_path / 'room.obj'
    room = trimesh.creation.box(extents=[2, 1, 1])
    source.write_text(trimesh.exchange.obj.export_obj(room))
    # Controls are explicitly after unit scaling; a 90-degree yaw and translation
    # let us verify the frame without relying on the registration implementation.
    points = np.array([[0,0,0], [2,0,0], [0,2,0], [0,0,1]], float)
    rotated = np.column_stack((-points[:,1], points[:,0], points[:,2]))
    target = rotated + [500, 800, 12]
    target[-1,2] += .2
    controls = {'schema': 'terra-controls-1', 'coordinate_convention': 'z-up-after-unit-scale',
                'target_coordinate_convention': 'z-up-metres',
                'target_frame': 'synthetic local survey metres', 'controls': [
                    {'id': f's{i}', 'scan': a.tolist(), 'survey': b.tolist(),
                     'role': 'fit' if i < 3 else 'check'}
                    for i,(a,b) in enumerate(zip(points,target))]}
    report = build_mesh_draft(source, tmp_path / 'out',
                              DraftConfig(unit_scale=2, max_samples=30000), controls=controls)
    assert report['registration']['fit']['max_m'] < 1e-9
    assert report['registration']['held_out_checks']['max_m'] == pytest.approx(.2)
    # Transformed room bounds are [499,798,11] to [501,802,13]. The local
    # translation must be reversible, including the target's absolute origin.
    np.testing.assert_allclose(report['transform']['local_translation_after_registration'],
                               [-499, -798, -11], atol=1e-8)
    assert report['config']['controls_sha256'] == report['registration']['controls_sha256']
    sections = json.loads((tmp_path / 'out/sections.json').read_text())['sections']
    assert all(s['area'] == pytest.approx(4) for s in sections)
    svg = (tmp_path / 'out/draft.svg').read_text()
    assert 'user control frame' in svg and 'in control frame' in svg
    assert report['evidence']['independent_survey_accuracy'] == 'unvalidated'
    # Bind reviews to controls even when only an absolute translation changes;
    # a map recentered at zero can otherwise look identical in both frames.
    old_hash = report['config']['controls_sha256']
    for row in controls['controls']:
        row['survey'][0] += 10
    changed = build_mesh_draft(source, tmp_path / 'shifted',
                               DraftConfig(unit_scale=2, max_samples=30000), controls=controls)
    assert changed['config']['controls_sha256'] != old_hash


def test_scale_fitting_without_explicit_controls_is_rejected_before_loading(tmp_path):
    with pytest.raises(ValueError, match='requires explicit controls'):
        build_mesh_draft(tmp_path / 'missing.obj', tmp_path / 'out',
                         DraftConfig(registration_scale=True))
    assert not (tmp_path / 'out').exists()


def test_existing_output_cannot_be_reused_or_mixed_with_failed_run(tmp_path):
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'manifest.json').write_text('previous run')
    with pytest.raises(ValueError, match='new run directory'):
        build_mesh_draft(tmp_path / 'missing.obj', out)
    assert (out / 'manifest.json').read_text() == 'previous run'


def test_source_identity_binds_external_loaded_geometry(tmp_path, monkeypatch):
    from cavemap import draft
    from cavemap.mesh_geometry import mesh_from_arrays
    source = tmp_path / 'scene.gltf'
    source.write_text('{"external_buffer": "scene.bin"}')
    def load_box(extents):
        box = trimesh.creation.box(extents=extents)
        mesh = mesh_from_arrays(box.vertices, box.faces)
        mesh.stats['y_up_to_z_up'] = False
        return mesh
    monkeypatch.setattr(draft, 'load_mesh', lambda *a, **k: load_box([4, 3, 2]))
    first = build_mesh_draft(source, tmp_path / 'one', DraftConfig(max_samples=1000))
    monkeypatch.setattr(draft, 'load_mesh', lambda *a, **k: load_box([4, 3, 3]))
    second = build_mesh_draft(source, tmp_path / 'two', DraftConfig(max_samples=1000))
    assert first['source_sha256'] == second['source_sha256']
    assert first['loaded_geometry_sha256'] != second['loaded_geometry_sha256']
    assert first['config']['loaded_geometry_sha256'] != second['config']['loaded_geometry_sha256']
