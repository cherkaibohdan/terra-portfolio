"""Independent detector checks using generated measurements and local LAS/LAZ."""

from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pytest

from cavemap.leads.raw_returns import Cloud, detect_returns
from scripts.terra_raw_returns import fixture_cloud, main, parse_bounds_file, run_fixture


def test_sloped_ground_cluster_single_duplicate_and_ghost():
    sites, report = detect_returns(fixture_cloud(0, 0), (-8, -8, 8, 8))
    assert [site['letter'] for site in sites] == ['A', 'B']
    by_category = {site['letter']: site for site in sites}
    cluster = by_category['A']
    low = [point for point in cluster['points'] if point['role'] == 'low']
    assert len(low) == 2
    assert {point['classification'] for point in low} == {7}
    assert {point['source_id'] for point in low} == {'11', '12'}
    assert 3.47 < abs(low[0]['dz']) < 3.53
    assert not any('acquisition_id' in point or 'pulse_id' in point for point in low)
    assert 1.67 < abs(by_category['B']['points'][0]['dz']) < 1.73
    assert report['anomalous_returns'] == 3
    assert report['coincident_returns_removed'] == 1
    assert report['excessive_depth'] == 1


def test_sparse_ground_keeps_original_low_returns():
    fixture = fixture_cloud(0, 0)
    observed = np.all(np.remainder(fixture.xyz_m[:, :2], 2.0) == 0, axis=1)
    use = observed | (fixture.classification != 2)
    sparse = Cloud(fixture.xyz_m[use], fixture.classification[use],
                   fixture.source_number[use], fixture.withheld[use])
    sites, report = detect_returns(sparse, (-8, -8, 8, 8))
    assert report['ground_positions'] == 225
    assert [site['letter'] for site in sites] == ['A', 'B']
    assert report['anomalous_returns'] == 3


def test_one_sided_and_steep_ground_are_not_extrapolated():
    fixture = fixture_cloud(0, 0)
    xyz = fixture.xyz_m
    mask = (xyz[:, 0] < -4) | (fixture.classification != 2)
    one_sided = Cloud(xyz[mask], fixture.classification[mask], fixture.source_number[mask], fixture.withheld[mask])
    sites, report = detect_returns(one_sided, (-8, -8, 8, 8))
    assert sites == []
    assert report['rejected_ground_fit'] >= 1
    steep = deepcopy(fixture)
    steep.xyz_m[:, 2] += steep.xyz_m[:, 0] * 1.5
    sites, report = detect_returns(steep, (-8, -8, 8, 8))
    assert sites == []
    assert report['rejected_ground_fit'] >= 1


def test_wall_discontinuity_does_not_become_a_deep_pin():
    fixture = fixture_cloud(0, 0)
    ground = fixture.classification == 2
    wall_xyz = fixture.xyz_m[ground].copy()
    wall_xyz[wall_xyz[:, 0] < 0, 2] -= 10.0
    candidate = np.array([[-0.25, 0.0, 90.0]])
    cloud = Cloud(
        np.concatenate((wall_xyz, candidate)),
        np.append(fixture.classification[ground], 7),
        np.ones(len(wall_xyz) + 1),
        np.zeros(len(wall_xyz) + 1, dtype=bool),
    )
    sites, report = detect_returns(cloud, (-2, -2, 2, 2))
    assert sites == []
    assert report['anomalous_returns'] == 0


def test_distant_or_non_ground_support_is_not_used():
    fixture = fixture_cloud(0, 0)
    fixture.withheld[fixture.classification == 2] = True
    with pytest.raises(ValueError, match='class-2 ground'):
        detect_returns(fixture, (-8, -8, 8, 8))
    fixture = fixture_cloud(0, 0)
    sites, report = detect_returns(fixture, (20, 20, 24, 24))
    assert sites == []
    assert report['distinct_possible_returns'] == 0


def test_coincident_horizontal_returns_remain_single_support():
    fixture = fixture_cloud(0, 0)
    fixture.xyz_m[-4, :2] = fixture.xyz_m[-5, :2]
    fixture.xyz_m[-4, 2] -= 6
    sites, _ = detect_returns(fixture, (-8, -8, 8, 8))
    assert [site['letter'] for site in sites] == ['B', 'B']
    assert any('one horizontal position' in warning for warning in sites[0]['warnings'])


def test_bounds_file_requires_numeric_ordered_wgs84(tmp_path):
    bounds = tmp_path / 'bounds.json'
    bounds.write_text('{"north":45.1,"west":-75,"east":-74.8,"south":45}', encoding='utf-8')
    assert parse_bounds_file(bounds) == (-75, 45, -74.8, 45.1)
    for bad in (
        {'west': False, 'south': 0, 'east': 1, 'north': 1},
        {'west': 1, 'south': 0, 'east': 0, 'north': 1},
        {'west': 0, 'south': 0, 'east': 1, 'north': 100},
        {'west': 0, 'south': 0, 'east': 1, 'north': 1, 'shape': 'polygon'},
    ):
        bounds.write_text(json.dumps(bad), encoding='utf-8')
        with pytest.raises(ValueError, match='Bounds file|Bounds must|WGS84 bounds'):
            parse_bounds_file(bounds)


def _verify_terra_adapter(batch, monkeypatch):
    pytest.importorskip('fastapi')
    app_path = Path(__file__).resolve().parents[1] / 'apps' / 'public_explore'
    monkeypatch.syspath_prepend(str(app_path))
    from raw_evidence import parse_batch
    source, sites = parse_batch(batch)
    assert len(sites) == 2
    assert source['source_crs'] == 'EPSG:32631'
    assert all(site['stage'] == 'raw' and site['points'] for site in sites)


def test_generated_fixture_is_deterministic_and_importable(monkeypatch):
    pytest.importorskip('pyproj')
    batch, report = run_fixture()
    assert batch == run_fixture()[0]
    assert report['excessive_depth'] == 1
    assert batch['source']['kind'] == 'synthetic'
    _verify_terra_adapter(batch, monkeypatch)


@pytest.mark.parametrize('suffix', ['.las', '.laz'])
def test_scans_a_real_point_cloud_file_with_bounds_file(suffix, tmp_path, monkeypatch):
    laspy = pytest.importorskip('laspy')
    pyproj = pytest.importorskip('pyproj')
    if suffix == '.laz' and not laspy.LazBackend.detect_available():
        pytest.skip('Install lazrs for LAZ verification')
    original = fixture_cloud()
    header = laspy.LasHeader(version='1.4', point_format=6)
    header.scales = np.array([0.001, 0.001, 0.001])
    header.offsets = np.array([500_000, 20_000, 0])
    header.add_crs(pyproj.CRS.from_epsg(32631))
    points = laspy.LasData(header)
    points.x, points.y, points.z = original.xyz_m.T
    points.classification = original.classification
    points.point_source_id = original.source_number
    source = tmp_path / ('synthetic' + suffix)
    points.write(source)
    bounds = tmp_path / 'bounds.json'
    projection = pyproj.Transformer.from_crs(32631, 4326, always_xy=True)
    rectangle = projection.transform_bounds(499_992, 19_992, 500_008, 20_008)
    bounds.write_text(json.dumps(dict(zip(['west', 'south', 'east', 'north'], rectangle))), encoding='utf-8')
    output = tmp_path / 'evidence.json'
    report = tmp_path / 'report.json'
    common = ['scan', '--input', str(source), '--bounds-file', str(bounds),
              '--dataset', 'Generated LAS samples', '--vertical-unit', 'm', '--vertical-datum', 'Synthetic datum',
              '--output', str(output), '--report', str(report), '--synthetic-input']
    assert main(common) == 0
    batch = json.loads(output.read_bytes())
    run = json.loads(report.read_bytes())
    assert run['scanned_input_points'] == len(original.xyz_m)
    assert run['anomalous_returns'] == 3
    assert run['coincident_returns_removed'] == 1
    assert run['excessive_depth'] == 1
    assert batch['source']['kind'] == 'synthetic'
    assert [site['letter'] for site in batch['sites']] == ['A', 'B']
    assert len(run['inputs'][0]['sha256']) == 64
    _verify_terra_adapter(batch, monkeypatch)


def test_scan_refuses_conflicting_embedded_crs(tmp_path, capsys):
    laspy = pytest.importorskip('laspy')
    pyproj = pytest.importorskip('pyproj')
    header = laspy.LasHeader(version='1.4', point_format=6)
    header.add_crs(pyproj.CRS.from_epsg(32631))
    points = laspy.LasData(header)
    points.X = np.array([1])
    points.Y = np.array([1])
    points.Z = np.array([1])
    source = tmp_path / 'test.las'
    points.write(source)
    with pytest.raises(SystemExit) as captured:
        main(['scan', '--input', str(source), '--bounds', '2', '0', '2.0001', '0.0001',
              '--dataset', 'fixture', '--vertical-unit', 'm', '--vertical-datum', 'Synthetic',
              '--source-crs', 'EPSG:32630', '--output', str(tmp_path / 'result.json')])
    assert captured.value.code == 2
    assert 'conflicts with embedded LAS metadata' in capsys.readouterr().err


def test_corrupt_las_has_a_clear_cli_error(tmp_path, capsys):
    pytest.importorskip('laspy')
    pytest.importorskip('pyproj')
    source = tmp_path / 'broken.las'
    source.write_bytes(b'corrupt input')
    with pytest.raises(SystemExit) as captured:
        main(['scan', '--input', str(source), '--bounds', '2', '0', '2.0001', '0.0001',
              '--dataset', 'fixture', '--vertical-unit', 'm', '--vertical-datum', 'Synthetic',
              '--output', str(tmp_path / 'result.json')])
    assert captured.value.code == 2
    assert 'LAS/LAZ could not be read' in capsys.readouterr().err


def test_scan_rejects_conflicting_vertical_unit(tmp_path, capsys):
    laspy = pytest.importorskip('laspy')
    pyproj = pytest.importorskip('pyproj')
    header = laspy.LasHeader(version='1.4', point_format=6)
    header.add_crs(pyproj.CRS.from_user_input('EPSG:32631+5703'))
    points = laspy.LasData(header)
    points.X = np.array([1])
    points.Y = np.array([1])
    points.Z = np.array([1])
    source = tmp_path / 'test.las'
    points.write(source)
    with pytest.raises(SystemExit) as captured:
        main(['scan', '--input', str(source), '--bounds', '2', '0', '2.0001', '0.0001',
              '--dataset', 'fixture', '--vertical-unit', 'ft', '--vertical-datum', 'Synthetic',
              '--output', str(tmp_path / 'result.json')])
    assert captured.value.code == 2
    assert 'vertical-unit conflicts with embedded LAS metadata' in capsys.readouterr().err
