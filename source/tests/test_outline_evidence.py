"""Clearance evidence must distinguish paired low surfaces from a single slope."""
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from cavemap.outline import PlanOutlines, outlines_svg, plan_outlines


def dense_surfaces(heights=(0., .2), slope=(0., 0.)):
    axis = np.arange(.006, 3., .0125)
    x, y = np.meshgrid(axis, axis)
    lower = slope[0]*x + slope[1]*y
    return np.vstack([np.column_stack((x.ravel(), y.ravel(), (lower + h).ravel())) for h in heights])


def test_twenty_centimetre_surface_pair_is_not_unknown_roof():
    result = plan_outlines(dense_surfaces(), cell=.1)
    assert result.very_low_zones
    assert result.stats['very_low_clearance_area_m2'] >= 8.
    assert result.stats['open_or_unscanned_roof_m2'] < .5
    assert 'not certified' in result.stats['very_low_clearance_evidence']


@pytest.mark.parametrize('slope', [(1., 0.), (0., 1.), (1., 1.), (2., -.5)])
def test_single_inclined_sheet_does_not_become_two_low_surfaces(slope):
    result = plan_outlines(dense_surfaces(heights=(0.,), slope=slope), cell=.1)
    assert result.stats['very_low_clearance_area_m2'] == 0
    assert not result.very_low_zones


def test_tilted_low_surface_pair_remains_visible():
    result = plan_outlines(dense_surfaces(slope=(.35, -.2)), cell=.1)
    assert result.very_low_zones
    assert result.stats['very_low_clearance_area_m2'] >= 8.


def test_single_horizontal_sheet_remains_unknown():
    result = plan_outlines(dense_surfaces(heights=(0.,)), cell=.1)
    assert result.stats['very_low_clearance_area_m2'] == 0
    assert result.open_zones


def test_sparse_two_points_do_not_establish_two_surface_bands():
    axis = np.arange(.025, 3., .1)
    x, y = np.meshgrid(axis, axis)
    floor = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    result = plan_outlines(np.vstack((floor, floor + [0, 0, .2])), cell=.1)
    assert not result.very_low_zones
    assert result.stats['very_low_clearance_area_m2'] == 0


def test_svg_exposes_low_separation_and_inferred_boundaries(tmp_path):
    result = plan_outlines(dense_surfaces(), cell=.1)
    # Populate a boundary to exercise legacy rendering independently of the
    # passage-interior detector, which need not accept a 20 cm space as a path.
    result.walls = [np.array([[0, 0], [3, 0], [3, 3], [0, 3], [0, 0]])]
    output = tmp_path / 'outline.svg'
    outlines_svg(output, result)
    root = ET.parse(output).getroot()
    layers = {node.get('id'): node for node in root.iter('{http://www.w3.org/2000/svg}g')}
    assert len(layers['very-low-clearance']) > 0
    assert layers['walls'].get('stroke-dasharray')
    assert 'inferred' in layers['walls'].get('{http://www.inkscape.org/namespaces/inkscape}label')


def test_existing_positional_outline_constructor_remains_compatible():
    old = PlanOutlines(.1, np.zeros(2), np.zeros((1, 1)), np.ones((1, 1)), [], [], [], [], {'old': 1})
    assert old.stats == {'old': 1}
    assert old.very_low_zones == []
