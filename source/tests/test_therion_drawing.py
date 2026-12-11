"""Coordinate, topology and provenance checks for editable native TH2 output."""
from copy import deepcopy
import json
import math
import re

import numpy as np
import pytest

from cavemap.draft_review import _canonical, _digest
from cavemap.therion_drawing import BASE_SCALE, UIS_UNIT_MODEL, export_therion_drawing


@pytest.fixture
def drawing():
    transform = 'translate(1040,2280) scale(28,-28)'
    outer = 'M 10,20 L 30,20 L 30,40 L 10,40 Z'
    # Both windings intentionally equal: native export must infer the hole from
    # containment, and reverse orientation without changing any coordinates.
    hole = 'M 15,25 L 20,25 L 20,30 L 15,30 Z'
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="2000" height="2000" viewBox="0 0 2000 2000">
      <g id="walls" transform="{transform}"><path d="{outer}"/><path d="{hole}"/></g>
      <g id="observed-extent" transform="{transform}"><path d="M 9,19 L 31,19 L 31,41 L 9,41 Z"/></g>
      <g id="breakdown" transform="{transform}">
       <g id="candidate-rock"><path d="M 22,22 L 26,22 L 26,26 L 22,26 Z"/>
         <path d="M 23,23 L 24,23 L 24,24 L 23,24 Z"/></g></g>
      <g id="floor-change" transform="{transform}"><g id="candidate-step">
       <path d="M 12,32 L 14,33 L 16,33"/><path d="M 12,32 L 12,31.85"/></g></g>
      <g id="profile"><path d="M 0,0 L 8,0"/></g>
    </svg>'''
    features = {'features': [{'id': 'candidate-rock', 'kind': 'breakdown'}, {'id': 'candidate-step', 'kind': 'floor-change'}]}
    manifest = {'source_sha256': 'a'*64, 'config': {'cell': .2}}
    review = {'schema':'terra-review-2', 'source_sha256': manifest['source_sha256'],
              'draft_sha256':_digest(svg), 'features_sha256':_digest(_canonical(features)),
              'config_sha256':_digest(_canonical(manifest['config'])), 'config':manifest['config'],
              'features': [{'id':'candidate-rock', 'kind':'breakdown', 'status':'accepted'},
                           {'id':'candidate-step', 'kind':'floor-change', 'status':'unreviewed'}], 'annotations':[]}
    return svg, features, manifest, review


def annotation(kind='flow', **kwargs):
    return {'id':'manual-'+kind, 'kind':kind, 'x':24., 'y':32., 'rotation':0., 'size':1.,
            'text':'hello' if kind == 'label' else '', 'status':'accepted', 'provenance':'manual',
            'created_at':'2026-09-28T22:00:00Z', 'changed_at':'2026-09-28T22:00:00Z', **kwargs}


def rebind(drawing, svg):
    _, features, manifest, review = drawing
    review = deepcopy(review)
    review['draft_sha256'] = _digest(svg)
    return svg, features, manifest, review


def line_block(th2, line_id):
    match = re.search(r'^line ([^\n]* -id '+re.escape(line_id)+r'(?= |$)[^\n]*)\n(.*?)^endline$', th2, re.M|re.S)
    assert match, line_id
    coords = np.array([[float(v) for v in line.split()] for line in match[2].strip().splitlines()])
    if '-close on' in match[1]:
        assert np.array_equal(coords[-1], coords[0]), 'Therion requires an explicitly repeated closing vertex'
        coords = coords[:-1]
    return match[1], coords


def signed_area(points):
    x, y = points.T
    return .5*np.sum(x*np.roll(y, -1)-y*np.roll(x, -1))


def test_outer_hole_topology_and_raw_coordinates_are_preserved(drawing):
    result = export_therion_drawing(*drawing)
    th2, report = result['th2'], result['report']
    outer_spec, outer = line_block(th2, 'terra_plan-wall-0')
    hole_spec, hole = line_block(th2, 'terra_plan-wall-1')
    assert '-outline out' in outer_spec and 'wall:presumed' in outer_spec
    assert '-outline in' in hole_spec and 'wall:presumed' in hole_spec
    assert signed_area(outer) == 400
    assert signed_area(hole) == -25
    assert sorted(map(tuple, outer)) == [(10,20),(10,40),(30,20),(30,40)]
    assert sorted(map(tuple, hole)) == [(15,25),(15,30),(20,25),(20,30)]
    assert 'translate(' not in th2 and 'point station' not in th2
    assert ' -projection none -scale 1 -walls off' in th2
    assert report['counts']['wall_outer_rings'] == report['counts']['wall_hole_rings'] == 1
    assert report['stations_created'] == 0
    assert report['navigation'] == 'not_validated'
    assert report['native_import_validation'] == 'not_tested_by_exporter'


def test_candidates_include_holes_and_direction_ticks_without_reclassification(drawing):
    result = export_therion_drawing(*drawing)
    th2 = result['th2']
    spec, points = line_block(th2, 'terra_plan-candidate-1-1')
    assert '-attr terrakind "breakdown"' in spec
    assert '-attr terrastatus "accepted"' in spec
    assert sorted(map(tuple, points)) == [(23,23),(23,24),(24,23),(24,24)]
    step_spec, step = line_block(th2, 'terra_plan-candidate-2-1')
    assert '-attr terrastatus "unreviewed"' in step_spec
    assert np.array_equal(step, [[12,32],[12,31.85]])
    assert result['report']['counts']['candidate_paths'] == 4
    assert 'rock-border' not in th2
    assert any('generic borders' in s for s in result['report']['warnings'])


def test_rejected_candidates_and_manual_marks_have_no_geometry(drawing):
    svg, features, manifest, review = drawing
    review['features'][0]['status'] = 'rejected'
    review['annotations'] = [annotation(status='rejected')]
    result = export_therion_drawing(svg, features, manifest, review)
    assert 'point 24 32' not in result['th2']
    assert 'M 22' not in result['th2']
    assert 'rejected candidate omitted: "candidate-rock"' in result['th2']
    assert result['report']['counts']['rejected_candidates'] == 1
    assert result['report']['counts']['rejected_manual'] == 1
    assert result['report']['counts']['candidate_paths'] == 2


@pytest.mark.parametrize('rotation,bearing', [(0,90),(90,0),(-90,180),(180,270),(-180,270),(37.2,52.8)])
@pytest.mark.parametrize('kind,native,multiplier', [('flow','water-flow',1),('slope','gradient',2)])
def test_direction_and_nominal_size_match_UIS_native_glyphs(drawing, rotation, bearing, kind, native, multiplier):
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation(kind, rotation=rotation, size=1.7)]
    result = export_therion_drawing(svg, features, manifest, review)
    point = next(line for line in result['th2'].splitlines() if f' {native} -id terra_plan-manual-' in line)
    assert f'24 32 {native}' in point
    assert float(re.search(r'-orientation (\S+)', point)[1]) == pytest.approx(bearing)
    scale = float(re.search(r'-scale (\S+)', point)[1])
    assert scale*UIS_UNIT_MODEL*multiplier == pytest.approx(1.7)
    assert '-attr terraprovenance "manual"' in point
    assert result['report']['recommended_layout']['base_scale'] == [1, BASE_SCALE]


def test_manual_boulder_coordinates_follow_rotated_review_exactly(drawing):
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation('boulder', rotation=90, size=2)]
    result = export_therion_drawing(svg, features, manifest, review)
    spec, points = line_block(result['th2'], 'terra_plan-manual-0')
    assert spec.startswith('rock-border ')
    assert '-outline none' in spec and '-attr terraextent "schematic"' in spec
    expected = np.array([[-.48,-.22],[-.26,.37],[.18,.43],[.48,.12],[.3,-.38]])
    expected = np.column_stack((-expected[:,1], expected[:,0]))*2+[24,32]
    assert sorted(map(tuple, np.round(points,10))) == sorted(map(tuple, np.round(expected,10)))
    assert signed_area(points) > 0


@pytest.mark.parametrize('kind', ['water','sump'])
def test_water_and_sump_are_editable_schematic_native_areas(drawing, kind):
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation(kind, rotation=90, size=2)]
    result = export_therion_drawing(svg, features, manifest, review)
    native = result['th2']
    assert f'area {kind} -id terra_plan-manual-0' in native
    assert '  terra_plan-manual-0-border\nendarea' in native
    assert '-attr terraextent "schematic"' in native
    block = re.search(r'line border -id terra_plan-manual-0-border[^\n]*\n(.*?)\nendline', native, re.S)[1]
    entries = [[float(n) for n in row.split()] for row in block.splitlines()]
    assert entries[0] == pytest.approx([24,33])
    assert len(entries) == 5 and all(len(row) == 6 for row in entries[1:])
    assert entries[-1][-2:] == pytest.approx(entries[0])


def test_literal_label_percent_hash_brackets_stay_inside_one_quoted_argument(drawing):
    svg, features, manifest, review = drawing
    text = 'pool # [rock] 25% $ & ! / ; : + = @'
    review['annotations'] = [annotation('label', text=text, rotation=30)]
    result = export_therion_drawing(svg, features, manifest, review)
    point = next(line for line in result['th2'].splitlines() if ' label -id terra_plan-manual-0 ' in line)
    assert 'label -id terra_plan-manual-0 -orientation 330 ' in point
    assert '-text "'+text+'"' in point
    assert result['th2'].count('\nendscrap') == 1
    assert any('font metrics' in w for w in result['report']['warnings'])


@pytest.mark.parametrize('text', ['<br>', '<script>alert(1)</script>', '<bf>pool', 'first\nsecond', 'tabs\there',
                                  '"quoted"', '\\input{example}', 'José', 'A_B', 'A^B', '|', '~', "Ian's"])
def test_unsupported_literal_label_does_not_silently_change_meaning(drawing, text):
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation('label', text=text)]
    with pytest.raises(ValueError, match='unsupported literal text'):
        export_therion_drawing(svg, features, manifest, review)


def test_rejected_unsupported_label_does_not_block_export(drawing):
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation('label', text='<br>', status='rejected')]
    assert export_therion_drawing(svg, features, manifest, review)['report']['counts']['rejected_manual'] == 1


@pytest.mark.parametrize('name', ['bad name','../path','line\nendscrap','1name','a'*65])
def test_inert_scrap_identifier_validation(drawing, name):
    with pytest.raises(ValueError, match='safe identifier'):
        export_therion_drawing(*drawing, scrap_name=name)


@pytest.mark.parametrize('binding', ['source_sha256','draft_sha256','features_sha256','config_sha256'])
def test_source_binding_is_enforced(drawing, binding):
    svg, features, manifest, review = drawing
    review[binding] = '0'*64
    with pytest.raises(ValueError, match='does not match'):
        export_therion_drawing(svg, features, manifest, review)


@pytest.mark.parametrize('ring', ['M 10,20 L 30,40 L 30,20 L 10,40 Z', 'M 10,20 L 20,20 L 30,20 Z'])
def test_invalid_wall_ring_fails_instead_of_repairing(drawing, ring):
    svg = drawing[0].replace('M 10,20 L 30,20 L 30,40 L 10,40 Z', ring)
    with pytest.raises(ValueError, match='Invalid or degenerate wall ring'):
        export_therion_drawing(*rebind(drawing, svg))


def test_touching_wall_rings_do_not_become_false_pillars(drawing):
    svg = drawing[0].replace('M 15,25 L 20,25 L 20,30 L 15,30 Z', 'M 10,25 L 20,25 L 20,30 L 10,30 Z')
    with pytest.raises(ValueError, match='cross or touch'):
        export_therion_drawing(*rebind(drawing, svg))


def test_extra_plan_transform_cannot_misplace_candidates(drawing):
    svg = drawing[0].replace('id="breakdown" transform="translate(1040,2280)', 'id="breakdown" transform="translate(0,0)')
    with pytest.raises(ValueError, match='inconsistent native coordinate'):
        export_therion_drawing(*rebind(drawing, svg))


def test_extent_only_is_not_promoted_to_wall(drawing):
    svg = re.sub(r'<g id="walls".*?</g>', '<g id="walls"/>', drawing[0], count=1)
    result = export_therion_drawing(*rebind(drawing, svg))
    assert '\nline wall' not in result['th2']
    assert result['report']['counts']['wall_outer_rings'] == 0
    assert any('not promoted' in w for w in result['report']['warnings'])


def test_excluded_sheet_geometry_is_explicit_and_input_remains_unchanged(drawing):
    original = deepcopy(drawing)
    result = export_therion_drawing(*drawing)
    assert drawing == original
    assert result['report']['excluded_svg_layers'] == ['profile']
    assert result['report']['source_sha256'] == drawing[3]['source_sha256']
    assert all(url.startswith('https://') for url in result['report']['format_sources'])
    json.dumps(result['report'], allow_nan=False)


def test_native_config_preserves_scale_and_excludes_fake_station_control(drawing):
    result = export_therion_drawing(*drawing)
    assert 'source reviewed.th2\n' in result['thconfig']
    assert 'base-scale 1 100\n' in result['thconfig']
    assert 'symbol-set UIS\n' in result['thconfig']
    assert ' -projection none -format svg ' in result['thconfig']
    assert 'station' not in result['th2'].replace('station ties', '').replace('station registration', '')


def test_native_compiler_preserves_rectangles_holes_direction_and_literal_text(drawing, tmp_path):
    """Actual Therion output, not a mirrored parser/serializer assertion.

    Set THERION_EXECUTABLE and put pdftex/mpost on PATH to enable. The SVG
    coordinates come from Therion's native MetaPost export, independently of
    Terra's serializer. This caught the lost closing vertex before release.
    """
    import os
    import subprocess
    import xml.etree.ElementTree as ET

    native = os.environ.get('THERION_EXECUTABLE')
    if not native:
        pytest.skip('THERION_EXECUTABLE not configured')
    svg, features, manifest, review = drawing
    review['annotations'] = [annotation('slope', id=f'manual-cardinal-{i}', x=12+4*i, y=36, rotation=angle)
                            for i, angle in enumerate((0,90,180,-90))]
    review['annotations'] += [annotation('label', text='pool # [rock] 25% $ &', x=12, y=22),
                             annotation('water', x=12,y=24), annotation('sump',x=24,y=24),
                             annotation('flow',x=26,y=30,status='unreviewed'), annotation('boulder',x=23,y=33)]
    result = export_therion_drawing(svg, features, manifest, review)
    (tmp_path/'reviewed.th2').write_text(result['th2'])
    (tmp_path/'thconfig').write_text(result['thconfig'] +
        'export map -projection none -format pdf -output preview.pdf -layout terra_preview\n')
    run = subprocess.run([native, 'thconfig'], cwd=tmp_path, text=True, capture_output=True, timeout=45)
    assert run.returncode == 0, run.stdout + run.stderr
    output = ET.parse(tmp_path/'reviewed-native.svg').getroot()
    paths = list(output.iter('{http://www.w3.org/2000/svg}path'))
    wall_paths = [p for p in paths if p.get('stroke-dasharray') == '6.000,6.000']
    assert len(wall_paths) == 2
    rectangles = []
    for path in wall_paths:
        d = path.get('d')
        assert re.fullmatch(r'[MLZ0-9., -]+', d), d
        points = np.array([float(v) for v in re.findall(r'-?\d+(?:\.\d+)?',d)]).reshape(-1,2)
        if np.array_equal(points[0],points[-1]):
            points = points[:-1]
        assert len(points) == 4, 'Native output must not lose the last corner'
        bounds = np.ptp(points,axis=0)
        assert bounds[0] == pytest.approx(bounds[1],abs=.02)
        assert all(abs(a[0]-b[0]) < .02 or abs(a[1]-b[1]) < .02
                   for a,b in zip(points,np.roll(points,-1,axis=0))), 'No false diagonal wall'
        rectangles.append(abs(signed_area(points)))
    assert max(rectangles)/min(rectangles) == pytest.approx(16, rel=.001)
    # Standard UIS gradient arrows are the only four straight shafts of one
    # nominal metre in this fixture. Recover directions from actual native SVG.
    directions = []
    for path in paths:
        d = path.get('d','')
        if not re.fullmatch(r'M-?[0-9.]+ -?[0-9.]+L-?[0-9.]+ -?[0-9.]+',d):
            continue
        points = np.array([float(v) for v in re.findall(r'-?\d+(?:\.\d+)?',d)]).reshape(2,2)
        delta = points[1]-points[0]
        if 28 <= np.linalg.norm(delta) <= 28.5:
            directions.append(tuple(np.round(delta/np.linalg.norm(delta)).astype(int)))
    assert sorted(directions) == sorted([(1,0),(0,1),(-1,0),(0,-1)])
    assert any('pattern_water_UIS' in p.get('fill','') for p in paths)
    assert any('pattern_sump_UIS' in p.get('fill','') for p in paths)
    pymupdf = pytest.importorskip('pymupdf')
    document = pymupdf.open(tmp_path/'preview.pdf')
    text = '\n'.join(page.get_text() for page in document)
    assert 'pool # [rock] 25% $ &' in text
    assert 'DRAFT - NOT VALIDATED FOR NAVIGATION' in text
    assert '[UNREVIEWED]' in text and '[UNREVIEWED CANDIDATE]' in text


def test_bound_but_unknown_plan_layer_is_not_silently_dropped(drawing):
    svg = drawing[0].replace('</svg>', '<g id="unexpected-detail" transform="translate(1040,2280) scale(28,-28)"><path d="M 11,11 L 12,12"/></g></svg>')
    with pytest.raises(ValueError, match='Unsupported drawing layer'):
        export_therion_drawing(*rebind(drawing, svg))


def test_candidate_geometry_missing_from_review_is_not_silently_dropped(drawing):
    svg = drawing[0].replace('<g id="candidate-rock">', '<g id="not-in-review"><path d="M 11,11 L 12,12"/></g><g id="candidate-rock">')
    with pytest.raises(ValueError, match='absent from the bound review'):
        export_therion_drawing(*rebind(drawing, svg))


def test_preserves_existing_source_frame_provenance_without_creating_ties(drawing):
    svg, features, manifest, review = drawing
    manifest['transform'] = {'local_translation_after_registration':[-100,-200,-300],
                             'unit_scale':.3048, 'rotation_matrix':[[1,0,0],[0,1,0],[0,0,1]]}
    manifest['registration'] = {'controls_sha256':'f'*64,'validation':{'status':'unvalidated'},
                                'provenance':'user-supplied'}
    manifest['evidence'] = {'physical_scale_verified':True}
    result = export_therion_drawing(svg, features, manifest, review)
    assert result['report']['source_frame']['transform'] == manifest['transform']
    assert result['report']['source_frame']['registration'] == manifest['registration']
    assert result['report']['source_frame']['physical_scale_verified'] is True
    assert result['report']['stations_created'] == 0
    _, coordinates = line_block(result['th2'],'terra_plan-wall-0')
    assert coordinates.min(axis=0).tolist() == [10,20]


def test_manual_user_ids_cannot_collide_with_generated_native_parts(drawing, tmp_path):
    import os
    import subprocess

    svg, features, manifest, review = drawing
    review['annotations'] = [annotation('water'), annotation('label',id='manual-water-border'),
                             annotation('boulder',status='unreviewed'),
                             annotation('label',id='manual-boulder-review'),
                             annotation('label',id='manual-boulder-edge-0')]
    result = export_therion_drawing(svg, features, manifest, review)
    ids = re.findall(r' -id (\S+)',result['th2'])
    assert len(ids) == len(set(ids))
    for annotation_item in review['annotations']:
        assert '-attr terrasourceid "'+annotation_item['id']+'"' in result['th2']
    native = os.environ.get('THERION_EXECUTABLE')
    if native:
        (tmp_path/'reviewed.th2').write_text(result['th2'])
        (tmp_path/'thconfig').write_text(result['thconfig'])
        run = subprocess.run([native,'thconfig'],cwd=tmp_path,text=True,capture_output=True,timeout=45)
        assert run.returncode == 0, run.stdout + run.stderr
        assert (tmp_path/'reviewed-native.svg').is_file()


def test_aggregate_geometry_budget_is_checked_before_binding_and_topology(drawing, monkeypatch):
    import cavemap.therion_drawing as native

    monkeypatch.setattr(native, 'MAX_VERTICES', 10)
    def unexpected(*args, **kwargs):
        raise AssertionError('Expensive binding/rendering reached before aggregate budget')
    monkeypatch.setattr(native, 'export_reviewed_svg', unexpected)
    with pytest.raises(ValueError, match='total vertex budget'):
        native.export_therion_drawing(*drawing)


def test_source_character_budget_rejects_before_xml_allocation(drawing, monkeypatch):
    import cavemap.therion_drawing as native

    monkeypatch.setattr(native, 'MAX_SVG_CHARACTERS', 100)
    with pytest.raises(ValueError, match='character budget'):
        native.export_therion_drawing(*drawing)


@pytest.mark.parametrize('transform', ['translate(1040,2280) scale(28, -28)', 'translate(0,0)', ''])
def test_unknown_group_transform_cannot_hide_omitted_geometry(drawing, transform):
    svg = drawing[0].replace('</svg>', f'<g id="additional-plan" transform="{transform}"><path d="M 11,21 L 12,22"/></g></svg>')
    with pytest.raises(ValueError, match='Unsupported drawing layer'):
        export_therion_drawing(*rebind(drawing, svg))


def test_unknown_unnamed_group_and_top_level_path_are_not_silently_dropped(drawing):
    for extra in ('<g><path d="M 11,21 L 12,22"/></g>', '<path d="M 11,21 L 12,22"/>', '<rect x="11" y="21" width="1" height="1"/>'):
        svg = drawing[0].replace('</svg>', extra+'</svg>')
        with pytest.raises(ValueError, match='Unsupported.*geometry'):
            export_therion_drawing(*rebind(drawing, svg))


@pytest.fixture
def sectional_drawing(drawing):
    import hashlib

    svg, features, manifest, review = deepcopy(drawing)
    profile = {'origin':[20.,30.,2.], 'horizontal_axis':[1.,0.,0.], 'vertical_axis':[0.,0.,1.],
               'heading_degrees':90.,'polylines':[[[0.,-2.],[6.,-2.],[6.,2.],[0.,2.],[0.,-2.]]],
               'closed':[True], 'warnings':['Projection loses depth.']}
    first = {'origin':[12.,24.,1.], 'normal':[1.,0.,0.], 'horizontal_axis':[0.,1.,0.], 'vertical_axis':[0.,0.,1.],
             'polylines':[[[-2.,-1.],[-2.,2.],[2.,2.]]], 'closed':[False], 'area':None, 'warnings':['Open geometry.']}
    second = {'origin':[24.,25.,2.], 'normal':[1.,0.,0.], 'horizontal_axis':[0.,1.,0.], 'vertical_axis':[0.,0.,1.],
              'polylines':[[[4.,1.],[6.,1.],[6.,4.],[4.,4.],[4.,1.]]], 'closed':[True], 'area':6., 'warnings':[]}
    svg = svg.replace('<g id="profile"><path d="M 0,0 L 8,0"/></g>', '''
      <g id="profile" transform="translate(40,500) scale(28,-28)"><path d="M 0,-2 L 6,-2 L 6,2 L 0,2 L 0,-2 Z"/></g>
      <g id="sections">
       <g id="section-1" transform="translate(100,650) scale(28,-28)"><path d="M -2,-1 L -2,2 L 2,2"/></g>
       <g id="section-2" transform="translate(300,650) scale(28,-28)"><path d="M 4,1 L 6,1 L 6,4 L 4,4 L 4,1 Z"/></g>
      </g>
      <g id="section-locations" transform="translate(1040,2280) scale(28,-28)">
       <path d="M 12,22 L 12,26"/><path d="M 24,29 L 24,31"/>
      </g>''')
    review['draft_sha256'] = _digest(svg)
    text = json.dumps({'sections':[first,second], 'profile':profile},indent=2)+'\n'
    manifest['outputs'] = {'sections.json':hashlib.sha256(text.encode()).hexdigest()}
    return (svg,features,manifest,review), text


def section_record_change(fixture, change):
    import hashlib

    drawing, text = deepcopy(fixture)
    data = json.loads(text)
    change(data)
    text = json.dumps(data,indent=2)+'\n'
    drawing[2]['outputs']['sections.json'] = hashlib.sha256(text.encode()).hexdigest()
    return drawing, text


def test_native_cross_sections_preserve_local_frame_and_open_gap(sectional_drawing):
    drawing, sections_text = sectional_drawing
    result = export_therion_drawing(*drawing,sections_text=sections_text)
    th2, report = result['th2'], result['report']
    first_spec, first = line_block(th2,'terra_plan-section-1-path-0')
    second_spec, second = line_block(th2,'terra_plan-section-2-path-0')
    assert first_spec.startswith('border ') and '-close off' in first_spec and '-outline none' in first_spec
    assert np.array_equal(first,[[-2,-1],[-2,2],[2,2]])
    assert '-close on' in second_spec and np.array_equal(second,[[4,1],[6,1],[6,4],[4,4]])
    assert 'point 12 24 label -id terra_plan-section-1-plan-label' in th2
    assert 'point 24 25 label -id terra_plan-section-2-plan-label' in th2
    views = {view['id']:view for view in report['auxiliary_views']}
    assert views['section-1']['frame']['origin'] == [12,24,1]
    assert views['section-1']['frame']['horizontal_axis'] == [0,1,0]
    assert views['section-1']['frame']['vertical_axis'] == [0,0,1]
    assert views['section-1']['plan_cut'] == [[12,22],[12,26]]
    assert views['section-1']['model_bounds'] == [-2,-1,2,2]
    assert views['section-1']['area_model_m2'] is None
    assert views['section-1']['open_path_count'] == 1
    assert views['section-2']['area_model_m2'] == 6
    assert report['stations_created'] == 0
    assert report['sections_sha256'] == drawing[2]['outputs']['sections.json']
    assert 'sections' not in report['excluded_svg_layers']
    assert 'profile' not in report['excluded_svg_layers']


def test_profile_stays_a_projection_not_a_measured_section(sectional_drawing):
    drawing, sections_text = sectional_drawing
    result = export_therion_drawing(*drawing,sections_text=sections_text)
    spec, geometry = line_block(result['th2'],'terra_plan-profile-path-0')
    assert spec.startswith('border ') and '-outline none' in spec
    assert np.array_equal(geometry,[[0,-2],[6,-2],[6,2],[0,2]])
    profile = result['report']['auxiliary_views'][0]
    assert profile['kind'] == 'profile' and profile['frame']['heading_degrees'] == 90
    assert 'depth is projected away' in profile['coordinate_definition']
    assert 'PROJECTED SILHOUETTE' in result['th2']
    assert profile['native_metres_per_drawing_unit'] == 1


def test_auxiliary_sheet_placement_is_outside_plan_and_remains_editable(sectional_drawing):
    drawing, sections_text = sectional_drawing
    result = export_therion_drawing(*drawing,sections_text=sections_text)
    views = result['report']['auxiliary_views']
    ids = re.findall(r' -id (\S+)',result['th2'])
    assert len(ids) == len(set(ids))
    for view in views:
        name = view['native_scrap']
        assert f'scrap {name} -projection none -scale 1 -walls off' in result['th2']
        assert f' -scrap {name} -align top-right' in result['th2']
        assert view['sheet_anchor'][1] < 19
        assert 'not a station tie' in view['sheet_alignment']
    assert views[1]['sheet_anchor'][1] < views[0]['sheet_anchor'][1]
    assert views[2]['sheet_anchor'][0] > views[1]['sheet_anchor'][0]


def test_stale_section_document_is_rejected_even_if_valid_json(sectional_drawing):
    drawing, sections_text = sectional_drawing
    with pytest.raises(ValueError,match='manifest hash'):
        export_therion_drawing(*drawing,sections_text=sections_text+' ')


@pytest.mark.parametrize('field,value', [('normal',[0,1,0]),('horizontal_axis',[0,2,0]),('vertical_axis',[1,0,0])])
def test_section_frame_cannot_lie_about_metric_axes(sectional_drawing,field,value):
    drawing, text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update({field:value}))
    with pytest.raises(ValueError,match='axes|frame|vectors'):
        export_therion_drawing(*drawing,sections_text=text)


def test_source_slice_origin_must_match_plan_cut_location(sectional_drawing):
    drawing, text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(origin=[15,24,1]))
    with pytest.raises(ValueError,match='cut coordinates'):
        export_therion_drawing(*drawing,sections_text=text)


def test_source_auxiliary_geometry_must_match_bound_svg(sectional_drawing):
    def shift(data):
        data['sections'][0]['polylines'][0][0][0] += .01
    drawing, text = section_record_change(sectional_drawing,shift)
    with pytest.raises(ValueError,match='geometry differs'):
        export_therion_drawing(*drawing,sections_text=text)


def test_source_auxiliary_closed_status_is_not_inferred_from_appearance(sectional_drawing):
    drawing, text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(closed=[True]))
    with pytest.raises(ValueError,match='closure'):
        export_therion_drawing(*drawing,sections_text=text)


def test_source_auxiliary_metric_scale_cannot_be_changed(sectional_drawing):
    drawing, text = deepcopy(sectional_drawing)
    svg = drawing[0].replace('translate(100,650) scale(28,-28)','translate(100,650) scale(56,-56)')
    drawing = rebind(drawing,svg)
    with pytest.raises(ValueError,match='metric scale'):
        export_therion_drawing(*drawing,sections_text=text)


def test_without_section_provenance_omission_remains_explicit(sectional_drawing):
    drawing, _ = sectional_drawing
    result = export_therion_drawing(*drawing)
    assert result['report']['auxiliary_views'] == []
    assert {'profile','sections'} <= set(result['report']['excluded_svg_layers'])


def test_nonfinite_extra_section_metadata_is_rejected_before_export(sectional_drawing):
    drawing,text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(area=float('inf')))
    with pytest.raises(ValueError,match='nonfinite|finite JSON'):
        export_therion_drawing(*drawing,sections_text=text)


def test_empty_section_remains_explicit_without_closed_geometry(sectional_drawing):
    drawing,text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(polylines=[],closed=[]))
    svg = drawing[0].replace('<path d="M -2,-1 L -2,2 L 2,2"/>','').replace('M 12,22 L 12,26','M 12,24 L 12,24')
    result = export_therion_drawing(*rebind(drawing,svg),sections_text=text)
    view = result['report']['auxiliary_views'][1]
    assert view['path_count'] == 0 and view['model_bounds'] is None
    assert 'No supported slice geometry' in result['th2']
    assert 'terra_plan-section-1-path-' not in result['th2']


def test_native_sections_compile_with_true_dimensions_and_open_paths(sectional_drawing,tmp_path):
    import os
    import subprocess
    import xml.etree.ElementTree as ET

    binary = os.environ.get('THERION_EXECUTABLE')
    if not binary:
        pytest.skip('THERION_EXECUTABLE not configured')
    drawing,text = sectional_drawing
    result = export_therion_drawing(*drawing,sections_text=text)
    (tmp_path/'reviewed.th2').write_text(result['th2'])
    (tmp_path/'thconfig').write_text(result['thconfig'] +
        'export map -projection none -format pdf -output sections.pdf -layout terra_preview\n')
    run = subprocess.run([binary,'thconfig'],cwd=tmp_path,text=True,capture_output=True,timeout=45)
    assert run.returncode == 0,run.stdout+run.stderr
    root = ET.parse(tmp_path/'reviewed-native.svg').getroot()
    s = '{http://www.w3.org/2000/svg}'
    for name, expected_width, expected_height, closed in [('section-1',4,3,False),('section-2',2,3,True),('profile',6,4,True)]:
        groups = [g for g in root.iter(s+'g') if g.get('id','').startswith('terra_plan-'+name+'._:unclipped_content:')]
        assert len(groups) == 1,name
        paths = list(groups[0].iter(s+'path'))
        assert len(paths) == 1
        d = paths[0].get('d')
        assert d.endswith('Z') == closed
        vertices = np.array([float(n) for n in re.findall(r'-?\d+(?:\.\d+)?',d)]).reshape(-1,2)
        width,height = np.ptp(vertices,axis=0)/ (72/.0254/100)
        assert width == pytest.approx(expected_width,abs=.001)
        assert height == pytest.approx(expected_height,abs=.001)
        assert len(vertices) == (4 if closed else 3)
    pymupdf = pytest.importorskip('pymupdf')
    pdf = pymupdf.open(tmp_path/'sections.pdf')
    text = '\n'.join(page.get_text() for page in pdf)
    assert 'S1 / MESH CROSS-SECTION' in text and 'S2 / MESH CROSS-SECTION' in text
    assert 'PROFILE / PROJECTED SILHOUETTE' in text
    assert '1 open curves; gaps preserved' in text


def test_profile_heading_must_match_source_coordinate_axes(sectional_drawing):
    drawing,text = section_record_change(sectional_drawing,lambda data:data['profile'].update(heading_degrees=0))
    with pytest.raises(ValueError,match='heading disagrees'):
        export_therion_drawing(*drawing,sections_text=text)


def test_null_profile_metadata_fails_with_controlled_error(sectional_drawing):
    drawing,text = section_record_change(sectional_drawing,lambda data:data.update(profile=None))
    with pytest.raises(ValueError,match='profile metadata'):
        export_therion_drawing(*drawing,sections_text=text)


def test_open_slice_cannot_be_exported_with_an_area_claim(sectional_drawing):
    drawing,text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(area=5))
    with pytest.raises(ValueError,match='closed geometry'):
        export_therion_drawing(*drawing,sections_text=text)


def test_section_hole_keeps_both_exact_native_boundaries(sectional_drawing):
    outer = [[-2,-1],[2,-1],[2,2],[-2,2],[-2,-1]]
    hole = [[-1,0],[1,0],[1,1],[-1,1],[-1,0]]
    drawing,text = section_record_change(sectional_drawing,lambda data:data['sections'][0].update(polylines=[outer,hole],closed=[True,True],area=10))
    svg = drawing[0].replace('M -2,-1 L -2,2 L 2,2', 'M -2,-1 L 2,-1 L 2,2 L -2,2 L -2,-1 Z"/><path d="M -1,0 L 1,0 L 1,1 L -1,1 L -1,0 Z')
    result = export_therion_drawing(*rebind(drawing,svg),sections_text=text)
    outer_spec,outer_native = line_block(result['th2'],'terra_plan-section-1-path-0')
    hole_spec,hole_native = line_block(result['th2'],'terra_plan-section-1-path-1')
    assert np.array_equal(outer_native,outer[:-1])
    assert np.array_equal(hole_native,hole[:-1])
    assert '-outline none' in outer_spec and '-outline none' in hole_spec
    assert result['report']['auxiliary_views'][1]['closed_path_count'] == 2
