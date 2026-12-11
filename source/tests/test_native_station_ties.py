"""Survey-target ties must preserve registered geometry and held-out evidence."""
from copy import deepcopy
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation
from scipy.spatial.distance import cdist

from cavemap.draft import DraftConfig, build_mesh_draft
from cavemap.draft_review import _canonical, _digest
from cavemap.mesh_registration import fit_controls
from cavemap.native_station_ties import coordinate_frame_digest
from cavemap.therion_drawing import export_therion_drawing

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/export_reviewed_map.py'


def review_for(svg, features, manifest):
    return {'schema': 'terra-review-2', 'source_sha256': manifest['source_sha256'],
            'draft_sha256': _digest(svg), 'features_sha256': _digest(_canonical(features)),
            'config_sha256': _digest(_canonical(manifest['config'])), 'config': deepcopy(manifest['config']),
            'features': [{'id': f['id'], 'kind': f['kind'], 'status': 'unreviewed'} for f in features['features']],
            'annotations': []}


@pytest.fixture(scope='module')
def registered(tmp_path_factory):
    root = tmp_path_factory.mktemp('station-ties')
    mesh = trimesh.creation.box(extents=[30, 10, 5])
    mesh.vertices += [15, 5, 2.5]
    axis = np.array([[1,0,0], [0,0,-1], [0,1,0]])
    raw = trimesh.Trimesh(mesh.vertices @ axis / .3048, mesh.faces, process=False)
    source = root/'y-up-feet.ply'; raw.export(source)
    rotation = Rotation.from_euler('xyz', [-11,15,37], degrees=True).as_matrix()
    scan = np.array([[1,1,1], [27,1,2], [2,8,3], [8,4,2], [21,6,4], [15,2,.5]])
    target = 1.03 * scan @ rotation.T + [500000,4000000,345]
    target[:3] += [[.015,-.008,.004], [-.01,.006,-.003], [.004,.012,-.006]]
    target[5] += [0,0,.60]
    controls = {'schema': 'terra-controls-1', 'coordinate_convention': 'z-up-after-unit-scale',
                'target_coordinate_convention': 'z-up-metres', 'target_frame': 'Synthetic ENU frame',
                'controls': [{'id': f'control-{i}', 'scan': a.tolist(), 'survey': b.tolist(),
                              'role': 'fit' if i < 3 else 'check'} for i,(a,b) in enumerate(zip(scan,target))]}
    names = [f'branch.{i+1}' for i in range(6)]
    bindings = {'schema': 'terra-station-bindings-1', 'target_frame': controls['target_frame'],
                'reference_provenance': 'Synthetic adjusted coordinate fixture; not field measurements.',
                'bindings': [{'control_id': row['id'], 'station_name': name} for row,name in zip(controls['controls'],names)]}
    configs = DraftConfig(unit_scale=.3048, y_up=True, registration_scale=True, max_samples=5000,
                          cell=.3, candidate_cell=.3, section_count=2, profile_heading=37)
    cases = []
    for suffix, shift in [('base', [0,0,0]), ('changed-check', [4,-3,7])]:
        ctrl = deepcopy(controls); ctrl['controls'][5]['survey'] = (target[5] + shift).tolist()
        directory = root/suffix; directory.mkdir()
        draft = directory/'draft'; build_mesh_draft(source, draft, configs, controls=ctrl)
        manifest = json.loads((draft/'manifest.json').read_text())
        features = json.loads((draft/'features.json').read_text())
        svg = (draft/'draft.svg').read_text()
        stations = {n: np.asarray(row['survey']) for n,row in zip(names,ctrl['controls'])}
        case = dict(draft=draft, svg=svg, features=features, manifest=manifest, controls=ctrl,
                    stations=stations, bindings=deepcopy(bindings), sections=(draft/'sections.json').read_text())
        case['review'] = review_for(svg,features,manifest)
        for name,data in [('controls.json',ctrl), ('bindings.json',bindings), ('review.json',case['review'])]:
            (directory/name).write_text(json.dumps(data))
        with (directory/'stations.csv').open('w') as f:
            writer = csv.writer(f); writer.writerow(['name','x','y','z'])
            writer.writerows([[n,*xyz] for n,xyz in stations.items()])
        cases.append(case)
    return cases


def exported(case):
    return export_therion_drawing(case['svg'], case['features'], case['manifest'], case['review'],
        sections_text=case['sections'], controls=case['controls'], stations=case['stations'], station_bindings=case['bindings'])


def refresh_frame(case):
    m = case['manifest']
    m['config']['coordinate_frame_sha256'] = coordinate_frame_digest(m['transform'],m['registration'])
    case['review'] = review_for(case['svg'],case['features'],m)


def station_points(text):
    return {n: np.array([float(x),float(y)]) for x,y,n in re.findall(
        r'^point (\S+) (\S+) station -name (\S+)@terra_reference',text,re.M)}


def test_target_stations_link_native_plan_without_second_transform(registered):
    case = registered[0]; native = exported(case); report = native['report']
    assert report['status'] == 'editable_survey_linked_draft'
    assert report['projection'] == 'plan'
    assert report['stations_created'] == report['station_ties']['shots_created'] == 0
    assert report['survey_stations_referenced'] == 6
    points = station_points(native['th2'])
    assert set(points) == {'branch.1','branch.2','branch.3'}
    local = np.asarray(case['manifest']['transform']['local_translation_after_registration'])
    for name,p in points.items():
        np.testing.assert_allclose(p, (case['stations'][name]+local)[:2], atol=1e-10, rtol=0)
    assert '-stations [branch.4@terra_reference branch.5@terra_reference branch.6@terra_reference]' in native['th2']
    assert report['station_ties']['north_reference'] == 'unknown'
    assert 'symbol-hide special north-arrow' in native['thconfig']
    assert 'data normal' not in native['extra_files']['registered-survey.th']
    assert 'data cartesian' not in native['extra_files']['registered-survey.th']
    assert native['extra_files']['registered-survey.th'].count('  fix ') == 6
    assert report['source_frame']['registration']['held_out_checks']['max_m'] > .6
    assert report['independent_survey_accuracy'] == 'unvalidated'


def test_registered_profile_uses_z_and_correct_view_direction(registered):
    case = registered[0]; native = exported(case)
    assert native['report']['registered_profile']['therion_view_direction_degrees'] == 307
    text = native['extra_files']['registered-profile.th2']
    assert '-projection [elevation 307]' in text
    profile = json.loads(case['sections'])['profile']
    origin,u,v = [np.asarray(profile[k]) for k in ['origin','horizontal_axis','vertical_axis']]
    local = np.asarray(case['manifest']['transform']['local_translation_after_registration'])
    for name,p in station_points(text).items():
        xyz = case['stations'][name] + local - origin
        np.testing.assert_allclose(p, [xyz@u, xyz@v], atol=1e-10,rtol=0)
    assert 'scrap terra_plan-section-1 -projection none' in native['th2']
    for view in native['report']['auxiliary_views']:
        np.testing.assert_allclose(view['survey_origin_xyz'],np.asarray(view['frame']['origin'])-local)


def test_registered_frame_is_inside_review_bound_configuration(registered):
    case = registered[0]
    assert case['manifest']['config']['coordinate_frame_sha256'] == coordinate_frame_digest(
        case['manifest']['transform'],case['manifest']['registration'])
    changed = deepcopy(case)
    changed['manifest']['transform']['local_translation_after_registration'][2] += 15
    with pytest.raises(ValueError,match='Coordinate frame does not match'):
        exported(changed)
    # Merely updating a report and its config hash still cannot match the
    # original cartographic review's bound config.
    changed['manifest']['config']['coordinate_frame_sha256'] = coordinate_frame_digest(
        changed['manifest']['transform'],changed['manifest']['registration'])
    with pytest.raises(ValueError,match='does not match this source and draft'):
        exported(changed)


@pytest.mark.parametrize('fault, message', [
    ('legacy','regenerate'), ('control','Original controls'), ('fit-transform','original control fit'),
    ('units','unit scaling'), ('axis','axis rotation'), ('order','transform order'),
    ('csv','coordinates differ'), ('missing','cover every'), ('duplicate','distinct original'),
    ('frame','same target'), ('provenance','provenance'), ('name','Native station names'),
    ('source-geometry','axis-conversion evidence')])
def test_inconsistent_or_unsafe_station_inputs_reject(registered,fault,message):
    case = deepcopy(registered[0]); m = case['manifest']
    if fault == 'legacy':
        del m['config']['coordinate_frame_sha256']; case['review'] = review_for(case['svg'],case['features'],m)
    if fault == 'control': case['controls']['controls'][5]['survey'][0] += .1
    if fault == 'fit-transform': m['registration']['translation'][0] += 1; refresh_frame(case)
    if fault == 'units': m['transform']['unit_scale'] = 1.; refresh_frame(case)
    if fault == 'axis': m['transform']['rotation_matrix'] = np.eye(3).tolist(); refresh_frame(case)
    if fault == 'order': m['transform']['order'].reverse(); refresh_frame(case)
    if fault == 'csv': case['stations']['branch.1'][2] += .1
    if fault == 'missing': case['bindings']['bindings'].pop()
    if fault == 'duplicate': case['bindings']['bindings'][1]['control_id'] = 'control-0'
    if fault == 'frame': case['bindings']['target_frame'] = 'Different frame'
    if fault == 'source-geometry': m['source_geometry'] = None
    if fault == 'provenance': case['bindings']['reference_provenance'] = ''
    if fault == 'name':
        case['stations']['bad\nendsurvey'] = case['stations'].pop('branch.1')
        case['bindings']['bindings'][0]['station_name'] = 'bad\nendsurvey'
    with pytest.raises(ValueError,match=message): exported(case)


def test_predeclared_failed_checks_cannot_be_exported(registered):
    case = deepcopy(registered[0]); m = case['manifest']
    case['controls']['validation'] = {'max_fit_error_m': .1, 'max_check_error_m': .1, 'min_check_count': 3,
        'independent_measurements': True, 'reference_provenance': 'Synthetic fixture only'}
    m['registration'] = fit_controls(case['controls'],allow_scale=True).report
    assert m['registration']['validation']['status'] == 'failed'
    m['config']['controls_sha256'] = m['registration']['controls_sha256']; refresh_frame(case)
    with pytest.raises(ValueError,match='Control validation failed'): exported(case)


def cli(case, output, *extra):
    directory = case['draft'].parent
    return subprocess.run([sys.executable,str(SCRIPT),str(case['draft']),str(directory/'review.json'),str(output),
        '--therion','--controls',str(directory/'controls.json'),'--station-csv',str(directory/'stations.csv'),
        '--station-bindings',str(directory/'bindings.json'),*extra], text=True,capture_output=True,timeout=30)


def test_cli_native_files_and_original_inputs_are_hash_bound(registered,tmp_path):
    output = tmp_path/'native'; run = cli(registered[0],output)
    assert run.returncode == 0,run.stderr
    report = json.loads((output/'manifest.json').read_text())
    required = {'registered-survey.th','registered-profile.th2','registration-controls.json',
                'adjusted-stations.csv','station-bindings.json'}
    assert required <= set(report['outputs'])
    for name,digest in report['outputs'].items():
        assert hashlib.sha256((output/name).read_bytes()).hexdigest() == digest
    native = report['native_cartography']
    assert native['station_ties']['input_files_sha256'] == {n:report['outputs'][n] for n in
        ['registration-controls.json','adjusted-stations.csv','station-bindings.json']}


def _xvi(path):
    text = path.read_text()
    block = re.search(r'set XVIstations \{(.*?)\n\}',text,re.S)[1]
    points = {n:np.array([float(x),float(y)]) for x,y,n in re.findall(r'\{\s*([-\d.]+)\s+([-\d.]+)\s+(\S+)\}',block)}
    grid = list(map(float,re.search(r'set XVIgrid\s*\{([^}]+)\}',text)[1].split()))
    assert 'set XVIgrids {1.0 m}' in text
    return points,grid[2]


def _native_wall_paths(path):
    root = ET.parse(path).getroot()
    group = next(n for n in root.iter() if n.get('id') == 'terra_plan._:background:0')
    return [p.get('d') for p in group if p.tag.endswith('path')]


def _assert_native_geometry_in_station_frame(case, output, view):
    """Read real SVG station glyph centres and line endpoints, in metres.

    A known 1:100 page scale and supplied station positions establish only the
    SVG page translation. No fitted scale/rotation may hide wrong geometry.
    Therion emits station centre dots as a 0.001-point horizontal stroke.
    """
    number = r'[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?'
    scale = 72 / .0254 / 100  # Native SVG points per metre at the explicit 1:100 layout.
    profile = json.loads(case['sections'])['profile']
    local = np.asarray(case['manifest']['transform']['local_translation_after_registration'])
    xyz = np.array(list(case['stations'].values())) + local
    if view == 'plan':
        filename, prefix, expected_stations = 'reviewed-native.svg', 'terra_plan', xyz[:,:2]
    else:
        filename, prefix = 'registered-profile.svg', 'terra_plan-registered-profile'
        origin,u,v = [np.asarray(profile[k]) for k in ['origin','horizontal_axis','vertical_axis']]
        expected_stations = np.array([[(p-origin)@u,(p-origin)@v] for p in xyz])
    root = ET.parse(output/filename).getroot()
    group = next(g for g in root.iter() if g.get('id') == prefix+'._:unclipped_content:0')
    shift = np.array(list(map(float,re.findall(number,group.get('transform')))))
    centres = []
    for path in group:
        match = re.fullmatch('M('+number+') ('+number+')h0.001',path.get('d',''))
        if match:
            centres.append(np.array(list(map(float,match.groups()))) + shift)
    centres = np.array(centres)/scale
    assert centres.shape == expected_stations.shape
    # Determine one page-translation by matching the known station constellation.
    # Then independently compare geometry to source vertices in that same frame.
    offsets = centres - expected_stations[0]
    errors = [cdist(centres, expected_stations+offset).min(0).max() for offset in offsets]
    assert min(errors) < .001
    offset = offsets[np.argmin(errors)]
    if view == 'plan':
        group = next(g for g in root.iter() if g.get('id') == prefix+'._:background:0')
        shift = np.array(list(map(float,re.findall(number,group.get('transform')))))
        source = ET.fromstring(case['svg'])
        wall = next(g for g in source.iter() if g.get('id') == 'walls')
        expected = np.vstack([np.array(list(map(float,re.findall(number,path.get('d'))))).reshape(-1,2)
                              for path in wall])
        native_paths = [path.get('d') for path in group]
    else:
        assert len(profile['polylines']) == 1
        expected = np.asarray(profile['polylines'][0])
        native_paths = [group[0].get('d')]
    # MetaPost serializes plan lines as collinear cubic segments; retain their
    # end vertices, not the automatically inserted 1/3 and 2/3 control points.
    tokens = re.findall('[MLCZ]|'+number,' '.join(native_paths))
    coordinates, i = [], 0
    while i < len(tokens):
        command = tokens[i]; i += 1
        if command in ('M','L'):
            coordinates.append(list(map(float,tokens[i:i+2]))); i += 2
        elif command == 'C':
            coordinates.append(list(map(float,tokens[i+4:i+6]))); i += 6
        else:
            assert command == 'Z'
    actual = (np.asarray(coordinates)+shift)/scale-offset
    distances = cdist(actual,expected)
    assert max(distances.min(0).max(),distances.min(1).max()) < .001
    return actual


def test_actual_therion_preserves_walls_after_check_perturbation_and_projects_z(registered,tmp_path):
    executable = os.environ.get('THERION_EXECUTABLE')
    if not executable: pytest.skip('Set THERION_EXECUTABLE and provide MetaPost/pdfTeX on PATH')
    outputs = []
    for i,case in enumerate(registered):
        output = tmp_path/f'native-{i}'; run = cli(case,output)
        assert run.returncode == 0,run.stderr
        with (output/'thconfig').open('a') as f:
            f.write('export map -projection plan -format xvi -output plan.xvi\n')
            f.write('export map -projection [elevation 307] -format xvi -output profile.xvi\n')
        compiled = subprocess.run([executable,'--reproducible-output','thconfig'],cwd=output,text=True,
                                  capture_output=True,timeout=45)
        log = compiled.stdout+compiled.stderr
        assert compiled.returncode == 0 and 'error:' not in log.lower() and 'error --' not in log.lower(),log
        outputs.append(output)
    assert _native_wall_paths(outputs[0]/'reviewed-native.svg') == _native_wall_paths(outputs[1]/'reviewed-native.svg')
    for view in ['plan','profile']:
        geometry = [_assert_native_geometry_in_station_frame(case,output,view)
                    for case,output in zip(registered,outputs)]
        distances = cdist(*geometry)
        assert max(distances.min(0).max(),distances.min(1).max()) < .001
    angle = np.radians(37); horizontal = np.array([np.sin(angle),np.cos(angle),0])
    for view in ['plan','profile']:
        points,scale = _xvi(outputs[0]/f'{view}.xvi')
        target = registered[0]['stations']
        projected = {n: (p[:2] if view == 'plan' else np.array([p@horizontal,p[2]])) for n,p in target.items()}
        first = 'branch.1'
        for name in projected:
            np.testing.assert_allclose((points[name]-points[first])/scale,projected[name]-projected[first],atol=.001,rtol=0)
