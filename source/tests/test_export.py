import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from cavemap.export import stations_csv, survex, svg_plan
from cavemap.sections import Section, plan_walls
from cavemap.survey_io import read_station_csv, read_svx


def section(i, center, supported=True):
    boundary = np.array([[-1, -1], [2, -1], [2, 2], [-1, 2], [-1, -1]], float)
    return Section(station=i, center=np.asarray(center), tangent=np.array([0, 1, 0]),
                   right=np.array([1, 0, 0]), up=np.array([0, 0, 1]), local2d=boundary[:-1],
                   width=3, height=3, left_wall=-1, right_wall=2, floor=-1, ceiling=2,
                   area=9.0 if supported else None, area_status="estimated" if supported else "unavailable",
                   warnings=[] if supported else ["Boundary incomplete"], boundary2d=boundary if supported else None)


def test_anchored_export_preserves_xyz_without_polar_rounding_drift(tmp_path):
    points = np.array([[100, 200, 30], [100.123456, 209.987654, 31.345678], [106.765432, 215.55555, 36]], float)
    path = tmp_path / "draft.svx"
    survex(path, points, [])
    coords, _ = read_svx(path)
    np.testing.assert_allclose([coords[f"scan.{i}"] for i in range(3)], points, atol=1e-8, rtol=0)
    assert "GENERATED DRAFT" in path.read_text()
    assert "*fix 0 100." in path.read_text()


def test_station_csv_round_trip_and_missing_area(tmp_path):
    points = np.array([[100, 200, 30], [100, 205, 30], [100, 210, 30]], float)
    path = tmp_path / "stations.csv"
    stations_csv(path, points, [section(0, points[0]), section(1, points[1], supported=False)])
    coords = read_station_csv(path)
    np.testing.assert_allclose([coords[str(i)] for i in range(3)], points)
    import csv
    rows = list(csv.DictReader(path.open()))
    assert rows[1]["area_m2"] == "" and rows[1]["area_status"] == "unavailable"
    assert rows[2]["area_m2"] == "" and rows[2]["area_status"] == "unavailable"


def test_unsupported_section_is_not_exported_as_complete_lrud(tmp_path):
    points = np.array([[0, 0, 0], [0, 5, 0]], float)
    path = tmp_path / "draft.svx"
    survex(path, points, [section(0, points[0]), section(1, points[1], supported=False)])
    text = path.read_text().split("*data passage")[1]
    assert "0 1.000 2.000 2.000 1.000" in text
    assert "station 1: LRUD omitted" in text
    assert "\n1 " not in text


def test_outside_station_has_no_negative_native_lrud(tmp_path):
    points = np.array([[0, 0, 0], [0, 5, 0]], float)
    item = section(0, points[0])
    item.left_wall = 0.5
    path = tmp_path / "draft.svx"
    survex(path, points, [item])
    assert "station 0: LRUD omitted" in path.read_text()


@pytest.mark.parametrize("name", ["bad name", "scan\n*fix 0 0 0 0", "../scan"])
def test_invalid_survey_names_cannot_inject_commands(tmp_path, name):
    with pytest.raises(ValueError, match="name"):
        survex(tmp_path / "bad.svx", np.array([[0, 0, 0], [0, 1, 0]]), [], name=name)


@pytest.mark.parametrize("points", [np.empty((0, 3)), [[0, 0, 0]], [[0, 0, 0], [0, 0, 0]],
                                   [[0, 0, 0], [1, np.nan, 0]], [[0, 0], [1, 0]]])
def test_invalid_station_coordinates_are_not_written(tmp_path, points):
    path = tmp_path / "bad.svx"
    with pytest.raises(ValueError):
        survex(path, points, [])
    assert not path.exists()


def test_svg_does_not_connect_missing_sections_or_close_partial_boundary(tmp_path):
    points = np.array([[0, 0, 0], [0, 5, 0], [0, 10, 0]], float)
    sections = [section(0, points[0], False), section(2, points[2], False)]
    left, right = plan_walls(sections)
    path = tmp_path / "draft.svg"
    svg_plan(path, points, left, right, sections, section_every=1)
    root = ET.parse(path).getroot()
    ns = {"s": "http://www.w3.org/2000/svg"}
    walls = root.find("s:g[@id='walls']", ns)
    assert len(walls.findall("s:polyline", ns)) == 0
    assert len(walls.findall("s:circle", ns)) == 4
    cross = root.find("s:g[@id='cross-sections']", ns)
    assert len(cross.findall("s:polygon", ns)) == 0
    assert len(cross.findall("s:polyline", ns)) == 0
    assert len(cross.findall("s:circle", ns)) == 8


def native_available():
    cavern, dump = shutil.which("cavern"), shutil.which("dump3d")
    if not cavern or not dump:
        pytest.skip("native Survex cavern/dump3d not installed")
    check = subprocess.run([cavern, "--help"], capture_output=True, text=True)
    if "Can't open message file" in check.stderr or "Can't open message file" in check.stdout:
        pytest.skip("native Survex message files missing; set SURVEXLIB to its lib directory")
    return cavern, dump


def test_native_cavern_preserves_anchored_xyz_and_lrud(tmp_path):
    cavern, dump = native_available()
    points = np.array([[100, 200, 30], [100.123456, 209.987654, 31.345678], [106.765432, 215.55555, 36]], float)
    path = tmp_path / "native.svx"
    survex(path, points, [section(i, c) for i, c in enumerate(points)])
    native = subprocess.run([cavern, "-q", str(path)], cwd=tmp_path, capture_output=True, text=True)
    assert native.returncode == 0, native.stdout + native.stderr
    result = subprocess.run([dump, str(path.with_suffix(".3d"))], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    coords = {}
    for line in result.stdout.splitlines():
        match = re.match(r"NODE (\S+) (\S+) (\S+) \[scan\.(\d+)\]", line)
        if match:
            coords[int(match[4])] = [float(match[j]) for j in (1, 2, 3)]
    # Native .3d stores centimetres, so compare to its representable precision.
    np.testing.assert_allclose([coords[i] for i in range(3)], points, atol=0.0051, rtol=0)
    assert "XSECT 1.00 2.00 2.00 1.00" in result.stdout


def test_native_tube_does_not_bridge_unsupported_section(tmp_path):
    points = np.array([[0, 0, 0], [0, 5, 0], [0, 10, 0]], float)
    path = tmp_path / "gap.svx"
    survex(path, points, [section(0, points[0]), section(1, points[1], False), section(2, points[2])])
    assert path.read_text().count("*data passage station left right up down") == 2


def test_native_include_does_not_inherit_parent_unit_scale_or_calibration(tmp_path):
    cavern, dump = native_available()
    points = np.array([[100, 200, 30], [103, 204, 35]], float)
    path = tmp_path / "draft.svx"
    survex(path, points, [])
    wrapper = tmp_path / "parent.svx"
    wrapper.write_text("*units dx dy dz feet\n*calibrate dx dy dz 0 2\n*case toupper\n*include draft.svx\n")
    native = subprocess.run([cavern, "-q", str(wrapper)], cwd=tmp_path, capture_output=True, text=True)
    assert native.returncode == 0, native.stdout + native.stderr
    result = subprocess.run([dump, str(wrapper.with_suffix(".3d"))], capture_output=True, text=True)
    assert "NODE 103.00 204.00 35.00 [scan.1]" in result.stdout


def test_network_export_preserves_loop_station_identity_and_anchor(tmp_path):
    import networkx as nx
    from cavemap.network import Branch, Network
    from cavemap.export import survex_network

    xyz = np.array([[100, 200, 30], [110, 200, 30], [110, 210, 32], [100, 200, 30]], float)
    network = Network([Branch("B0", "0", "0", xyz)], {"0": xyz[0]}, nx.Graph())
    path = tmp_path / "loop.svx"
    survex_network(path, network)
    coords, legs = read_svx(path)
    assert len(coords) == 3 and len(legs) == 3
    assert legs[-1][1] == "scan.j0"
    for station, point in network.station_list():
        np.testing.assert_allclose(coords["scan." + station], point, atol=1e-8)


def test_network_export_rejects_mismatched_shared_junction(tmp_path):
    import networkx as nx
    from cavemap.network import Branch, Network
    from cavemap.export import survex_network

    a = np.array([[0, 0, 0], [0, 10, 0]], float)
    b = np.array([[0, 10.5, 0], [10, 20, 0]], float)
    network = Network([Branch("B0", "end", "0", a), Branch("B1", "0", "end", b)], {}, nx.Graph())
    with pytest.raises(ValueError, match="inconsistent"):
        survex_network(tmp_path / "bad.svx", network)
