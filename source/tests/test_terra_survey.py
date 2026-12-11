"""Survey reading and reduction: Survex, Compass and CSV plot the same cave."""

from __future__ import annotations

import math

import pytest

from cavemap.terra.survey import (
    SurveyError,
    parse_compass_dat,
    parse_svx,
    process_survey,
    reduce_survey,
)

LOOP_SVX = """
*begin cave
*entrance 1
*data normal from to tape compass clino left right up down
1 2 10.0 0 0 1 1 2 0.5
2 3 10.0 90 0 1 1 2 0.5
3 4 10.0 180 0 1 1 2 0.5
4 1 10.4 270 0 1 1 2 0.5   ; 0.4 m misclosure around the loop
*flags splay
2 2a 3 45 -10
*flags not splay
3 5 6.0 - down
*end cave
"""


def _station(result, name):
    return next(s for s in result["stations"] if s["name"] == name)


def test_square_loop_closes_and_counts():
    result = process_survey(LOOP_SVX, "loop.svx")
    stats = result["stats"]
    assert result["format"] == "survex"
    assert result["anchor"] == "cave.1"
    assert stats["loops"] == 1
    assert stats["stations"] == 5
    assert stats["splays"] == 1
    assert stats["length_m"] == pytest.approx(46.4)
    assert stats["depth_m"] == pytest.approx(6.0)
    # Least squares spreads the 0.4 m error, so no single leg carries it all.
    assert 0.0 < stats["max_leg_misclosure_m"] < 0.2
    corner = _station(result, "cave.3")
    assert corner["e"] == pytest.approx(10.0, abs=0.2)
    assert corner["n"] == pytest.approx(10.0, abs=0.2)
    assert _station(result, "cave.5")["z"] == pytest.approx(-6.0, abs=1e-6)
    assert len(result["walls"]) == 4


def test_units_declination_and_backsights():
    text = """
*units tape feet
*declination 10 degrees
*data normal from to tape compass backcompass clino backclino
a b 32.8084 80 260 0 0
"""
    result = reduce_survey(parse_svx(text))
    b = _station(result, "b")
    assert math.hypot(b["e"], b["n"]) == pytest.approx(10.0, abs=1e-3)
    assert b["e"] == pytest.approx(10.0, abs=1e-3)  # 80 + 10 declination = due east
    assert b["n"] == pytest.approx(0.0, abs=1e-3)


def test_equate_joins_two_namespaces():
    text = """
*begin upper
*data normal from to tape compass clino
1 2 5 0 0
*end upper
*begin lower
*data normal from to tape compass clino
1 2 5 90 -10
*end lower
*equate upper.2 lower.1
"""
    result = reduce_survey(parse_svx(text))
    assert result["stats"]["pieces"] == 1
    assert result["stats"]["stations"] == 3


def test_disconnected_pieces_are_reported_not_merged():
    text = "*data normal from to tape compass clino\n1 2 5 0 0\n7 8 5 0 0\n"
    result = reduce_survey(parse_svx(text))
    assert result["stats"]["pieces"] == 2
    assert any("disconnected" in w for w in result["warnings"])


COMPASS = """SECRET CAVE
SURVEY NAME: A
SURVEY DATE: 3 14 2026  COMMENT:entrance series
SURVEY TEAM:
R, I
DECLINATION:    0.00  FORMAT: DDDDUDLRLADN  CORRECTIONS:  0.00 0.00 0.00

        FROM           TO   LENGTH  BEARING      INC     LEFT       UP     DOWN    RIGHT   FLAGS  COMMENTS

         A1           A2    32.81     0.00     0.00     3.28     6.56     1.64     3.28
         A2           A3    32.81    90.00   -30.00     3.28     6.56     1.64     3.28
         A3           A4    10.00     0.00     0.00    -9.90    -9.90    -9.90    -9.90  #|L#
\x0c"""


def test_compass_feet_lrud_and_excluded_length():
    result = process_survey(COMPASS, "cave.dat")
    assert result["format"] == "compass"
    a2 = _station(result, "A2")
    assert a2["n"] == pytest.approx(10.0, abs=0.01)
    a3 = _station(result, "A3")
    assert a3["z"] == pytest.approx(-5.0, abs=0.01)
    # The L-flagged shot is plotted but excluded from survey length.
    assert result["stats"]["length_m"] == pytest.approx(20.0, abs=0.02)
    wall = next(w for w in result["walls"] if w["station"] == "A1")
    assert wall["up"] == pytest.approx(2.0, abs=0.01)


def test_csv_shot_list():
    text = "from,to,length,compass,clino\n0,1,4,0,0\n1,2,4,90,0\n1,,1.5,180,0\n"
    result = process_survey(text, "topodroid.csv")
    assert result["format"] == "csv"
    assert result["stats"]["legs"] == 2
    assert result["stats"]["splays"] == 1


def test_garbage_is_rejected_clearly():
    with pytest.raises(SurveyError):
        process_survey("hello world", "notes.svx")
    with pytest.raises(SurveyError):
        parse_compass_dat("nothing here")
