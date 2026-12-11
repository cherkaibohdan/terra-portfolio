import math

import numpy as np
import pytest

from cavemap.survey_io import read_svx


def svx(tmp_path, text, **kw):
    p = tmp_path / "t.svx"
    p.write_text(text)
    return read_svx(p, **kw)


def test_tape_units_switch_back_to_metres(tmp_path):
    coords, legs = svx(tmp_path, "*units tape feet\n1 2 10 90 0\n*units tape metres\n2 3 10 90 0\n")
    assert coords["3"][0] == pytest.approx(3.048 + 10)
    assert [t for _, _, t in legs] == pytest.approx([3.048, 10])


def test_compass_grads_does_not_rescale_clino(tmp_path):
    coords, _ = svx(tmp_path, "*units compass grads\n1 2 10 100 45\n")
    assert coords["2"] == pytest.approx([10 / math.sqrt(2), 0, 10 / math.sqrt(2)], abs=1e-9)


def test_clino_units_factor_and_percent(tmp_path):
    coords, _ = svx(tmp_path, "*units length 2 feet\n*units gradient percent\n1 2 5 0 100\n")
    h = 5 * 2 * 0.3048
    assert coords["2"] == pytest.approx([0, h / math.sqrt(2), h / math.sqrt(2)], abs=1e-9)


def test_begin_end_restores_units_and_data_order(tmp_path):
    text = """1 2 10 0 0
*begin sub
*units tape feet
*data normal from to compass clino tape
1 2 90 0 10
*end sub
2 3 10 0 0
*begin
*units tape yards
*end
3 4 10 0 0
"""
    coords, legs = svx(tmp_path, text, allow_disconnected=True)  # sub.* is intentionally separate
    assert coords["4"] == pytest.approx([0, 30, 0])
    assert ("sub.1", "sub.2", pytest.approx(3.048)) in legs


def test_station_names_follow_survex_default_lowercase(tmp_path):
    coords, _ = svx(tmp_path, "A b 10 0 0\nB c 10 90 0\n")
    assert coords["c"] == pytest.approx([10, 10, 0])


def test_fix_and_leg_names_match_case_insensitively(tmp_path):
    coords, _ = svx(tmp_path, "*fix A 0 0 0\na b 10 0 0\n")
    assert coords["b"] == pytest.approx([0, 10, 0])


def test_disconnected_components_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="not connected"):
        svx(tmp_path, "a b 10 0 0\nx y 10 0 0\n")


@pytest.mark.parametrize("cmd", ["*equate b child.x", "*declination 90 degrees", "*include other",
                                 "*case toupper", "*infer plumbs on", "*calibrate tape 0.1",
                                 "*sd tape 0.1 metres", "*alias station - ..", "*cs UTM30",
                                 "*set blank x09x20", "*EQUATE a b"])
def test_unsupported_commands_raise(tmp_path, cmd):
    with pytest.raises(NotImplementedError, match=rf"t\.svx:2: \*{cmd.split()[0][1:].lower()}"):
        svx(tmp_path, f"1 2 10 0 0\n{cmd}\n")


def test_harmless_commands_are_ignored(tmp_path):
    coords, _ = svx(tmp_path, "*title x\n*date 2026.09.18\n*team Ian notes\n1 2 10 0 0\n")
    assert np.allclose(coords["2"], [0, 10, 0])


@pytest.mark.parametrize("body", [
    "a b 10 - 0\n", "a b nan 90 0\n", "a b inf 90 0\n", "a b -10 90 0\n",
    "a b 10 90 100\n", "a b 10 999 0\n", "a b missing 90 0\n", "a b 10 90\n",
    "a b 10 90 0 extra\n", "*units tape 0 metres\na b 10 90 0\n",
    "*units tape nan metres\na b 10 90 0\n", "*fix a 1 2\na b 10 90 0\n",
    "*fix a 0 0 0\n*fix a 100 0 0\na b 10 90 0\n",
    "*fix a nan 0 0\na b 10 90 0\n", "*begin a\na b 10 90 0\n",
    "*begin a\na b 10 90 0\n*end b\n", "*data normal from to tape tape compass\na b 10 10 90\n",
])
def test_malformed_or_nonfinite_survey_fails_closed(tmp_path, body):
    with pytest.raises(ValueError):
        svx(tmp_path, body)


@pytest.mark.parametrize("columns", ["from to tape backcompass clino", "from to tape compass backclino",
                                    "from to tape compass backcompass clino", "from to backtape compass clino"])
def test_unsupported_back_readings_rejected_at_declaration(tmp_path, columns):
    with pytest.raises(NotImplementedError, match="columns"):
        svx(tmp_path, f"*data normal {columns}\na b 10 270 0\n")


def test_fix_without_coordinates_selects_requested_origin(tmp_path):
    coords, _ = svx(tmp_path, "*fix b\na b 10 90 0\n")
    assert coords["b"] == pytest.approx([0, 0, 0])
    assert coords["a"] == pytest.approx([-10, 0, 0], abs=1e-10)


def test_fix_coordinates_remain_metres_when_tape_is_feet(tmp_path):
    coords, _ = svx(tmp_path, "*units tape feet\n*fix a reference 100 200 30\na b 10 90 0\n")
    assert coords["b"] == pytest.approx([103.048, 200, 30])


def test_anonymous_wall_splays_do_not_alias_one_station(tmp_path):
    coords, legs = svx(tmp_path, "*fix a\na .. 3 90 0\na .. 4 270 0\na ... 5 0 0\na b 10 0 0\n")
    assert set(coords) == {"a", "b"}
    assert len(legs) == 1


def test_comma_delimited_native_syntax(tmp_path):
    coords, _ = svx(tmp_path, "a,b,10,90,0\n")
    assert coords["b"] == pytest.approx([10, 0, 0], abs=1e-10)


def test_cartesian_units_and_anchor(tmp_path):
    coords, legs = svx(tmp_path, "*fix a 100 200 30\n*cartesian true\n*units dx feet\n"
                      "*data cartesian to from dz dx dy\nb a 3 10 2\n")
    assert coords["b"] == pytest.approx([103.048, 202, 33])
    assert legs[0][2] == pytest.approx(np.linalg.norm([3.048, 2, 3]))


def test_bare_data_preserves_cartesian_columns(tmp_path):
    coords, _ = svx(tmp_path, "*data cartesian from to dx dy dz\na b 1 2 3\n*data\nb c 4 5 6\n")
    assert coords["c"] == pytest.approx([5, 7, 9])


def test_missing_bearing_is_valid_only_for_vertical_leg(tmp_path):
    coords, _ = svx(tmp_path, "a b 10 - up\n")
    assert coords["b"] == pytest.approx([0, 0, 10], abs=1e-9)


@pytest.mark.parametrize("body", [
    "a b 10 90 0\nb c 10 0 0\nc a 1 0 0\n",
    "*fix a 0 0 0\n*fix b 50 0 0\na b 10 90 0\n",
    "*fix a 0 0 0 1\na b 10 90 0\n",
    "a b 10 90 0\n*solve\n",
])
def test_adjustment_cannot_be_silently_ignored(tmp_path, body):
    with pytest.raises(NotImplementedError):
        svx(tmp_path, body)


@pytest.mark.parametrize("body", ["name,x,y,z\na,0,0,0\na,1,0,0\n", "a,,1,2,3\n", "a,0,nan,0\n",
                                  "a,0,inf,0\n", "a,0,1\n", "name,x,y,z\n"])
def test_bad_station_csv_fails_closed(tmp_path, body):
    from cavemap.survey_io import read_station_csv
    path = tmp_path / "stations.csv"
    path.write_text(body)
    with pytest.raises(ValueError):
        read_station_csv(path)


def test_station_csv_header_and_names_not_prefix_matched(tmp_path):
    from cavemap.survey_io import read_station_csv
    path = tmp_path / "stations.csv"
    path.write_text("station,x,y,z,notes\nnameplate,1,2,3,wall\n")
    assert read_station_csv(path)["nameplate"] == pytest.approx([1, 2, 3])
