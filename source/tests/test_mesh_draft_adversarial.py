"""Held-out analytic checks through real mesh roles and deterministic area samples.

These fixtures do not supply pre-labelled floor/ceiling masks. They challenge the
full role-to-candidate path, and deliberately include pure inclines and roof-only
relief that must not be represented as raised floor protrusions.
"""
import numpy as np
import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from cavemap.mesh_geometry import classify_surfaces, mesh_from_arrays, sample_mesh_surface
from cavemap.mesh_symbols import detect_mesh_candidates


def paired_heightfields(*, slope=(0., 0.), floor_block=False, roof_pendant=False,
                        roof=True, stacked=False, reverse=False):
    x, y = np.linspace(-3, 3, 81), np.linspace(-2, 2, 57)
    xx, yy = np.meshgrid(x, y, indexing='ij')
    zz = slope[0] * xx + slope[1] * yy
    plateau = (np.abs(xx) < 0.5) & (np.abs(yy) < 0.4)
    if floor_block:
        zz = np.where(plateau, 0.5, zz)
    floor = np.column_stack((xx.ravel(), yy.ravel(), zz.ravel()))
    faces = []
    for i in range(len(x) - 1):
        for j in range(len(y) - 1):
            a = i * len(y) + j
            faces.extend(((a, a + len(y), a + len(y) + 1),
                          (a, a + len(y) + 1, a + 1)))
    face_template = np.asarray(faces)
    vertices = [floor]
    faces = [face_template]
    if roof:
        ceiling = floor.copy()
        ceiling[:, 2] = 4 - (0.5 * plateau.ravel() if roof_pendant else 0)
        vertices.append(ceiling)
        faces.append(face_template + len(floor))
    if stacked:
        intermediate = floor.copy()
        intermediate[:, 2] = 1.5
        faces.append(face_template + sum(map(len, vertices)))
        vertices.append(intermediate)
    all_faces = np.vstack(faces)
    if reverse:
        all_faces = all_faces[:, ::-1]
    return mesh_from_arrays(np.vstack(vertices), all_faces)


def run_candidates(mesh, seed=0):
    roles = classify_surfaces(mesh)
    points, faces = sample_mesh_surface(mesh, 40_000, seed=seed)
    return detect_mesh_candidates(mesh, roles, points, faces), roles


def footprints(result):
    return [Polygon(feature.points, feature.holes) for feature in result.features
            if feature.kind in ('breakdown', 'rubble')]


def test_integrated_floor_block_is_recovered_with_real_surface_roles():
    result, roles = run_candidates(paired_heightfields(floor_block=True))
    assert roles.floor.any() and roles.ceiling.any()
    observed = unary_union(footprints(result))
    truth = box(-0.5, -0.4, 0.5, 0.4)
    assert observed.area > 0
    assert observed.intersection(truth).area / observed.union(truth).area >= 0.65
    assert observed.difference(truth).area < 0.02
    assert all(feature.evidence['status'] == 'candidate' for feature in result.features)


@pytest.mark.parametrize('slope', [(0.7, 0.), (0., 0.7), (0.55, 0.55), (1., 0.)])
def test_planar_incline_has_no_breakdown_even_at_scan_boundary(slope):
    result, roles = run_candidates(paired_heightfields(slope=slope))
    assert roles.floor.any(), 'the negative result must not come from missing floor labels'
    assert not footprints(result), 'a constant-gradient plane contains no raised floor protrusion'


def test_roof_pendant_does_not_become_floor_breakdown():
    result, roles = run_candidates(paired_heightfields(roof_pendant=True))
    assert roles.floor.any() and roles.ceiling.any()
    assert not footprints(result)
    assert not [f for f in result.features if f.kind == 'floor-change']


@pytest.mark.parametrize('kwargs', [dict(roof=False), dict(stacked=True)])
def test_missing_roof_and_stacked_roles_do_not_manufacture_floor_candidates(kwargs):
    result, roles = run_candidates(paired_heightfields(floor_block=True, **kwargs))
    assert not roles.floor.any()
    assert not footprints(result)
    assert result.stats['floor_support_model_m2'] == 0


def test_reversed_mesh_winding_keeps_observed_block_footprint():
    forward, _ = run_candidates(paired_heightfields(floor_block=True))
    reverse, _ = run_candidates(paired_heightfields(floor_block=True, reverse=True))
    a, b = unary_union(footprints(forward)), unary_union(footprints(reverse))
    assert a.area > 0 and b.area > 0
    assert a.intersection(b).area / a.union(b).area >= 0.95


def test_repeat_run_is_deterministic_through_real_classifier_and_sampling():
    mesh = paired_heightfields(floor_block=True)
    a, _ = run_candidates(mesh)
    b, _ = run_candidates(mesh)
    assert [f.id for f in a.features] == [f.id for f in b.features]
    assert all(np.array_equal(x.points, y.points) for x, y in zip(a.features, b.features))
