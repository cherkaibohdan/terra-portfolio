"""Relief recovery must add geometric evidence without inventing floor roles."""
import numpy as np
import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from cavemap.candidate_support import recover_candidate_surface
from cavemap.mesh_geometry import mesh_from_arrays, classify_surfaces
from cavemap.mesh_raster import rasterize_surfaces
from cavemap.mesh_symbols import detect_mesh_candidates


def inclined_scene(kind='protrusion'):
    x, y = np.linspace(-2, 2, 81), np.linspace(-1.5, 1.5, 61)
    X, Y = np.meshgrid(x, y, indexing='ij')
    Z = 0.3 * X
    if kind in ('protrusion', 'overhang', 'roof-only', 'stacked'):
        Z = Z + 0.7 * np.maximum(0, 1 - np.maximum(abs(X) / 0.45, abs(Y) / 0.35))
    if kind == 'sharp-step':
        Z = Z + 1.5 * (X > 0)
    vertices = np.column_stack((X.ravel(), Y.ravel(), Z.ravel()))
    a = (np.arange(len(x) - 1)[:, None] * len(y) + np.arange(len(y) - 1)).ravel()
    faces = np.concatenate((np.column_stack((a, a + len(y), a + len(y) + 1)),
                            np.column_stack((a, a + len(y) + 1, a + 1))))
    if kind != 'roof-only':
        vertices = np.concatenate((vertices, np.column_stack((X.ravel(), Y.ravel(),
                                                              (2.8 + 0.3 * X).ravel()))))
        faces = np.concatenate((faces, faces + X.size))
    if kind in ('overhang', 'stacked'):
        bx, by = (0.7, 0.6) if kind == 'overhang' else (2., 1.5)
        n = len(vertices)
        vertices = np.concatenate((vertices, [[-bx, -by, 1.4], [bx, -by, 1.4],
                                               [bx, by, 1.4], [-bx, by, 1.4]]))
        faces = np.concatenate((faces, [[n, n + 1, n + 2], [n, n + 2, n + 3]]))
    mesh = mesh_from_arrays(vertices, faces)
    return mesh, classify_surfaces(mesh)


def original_raster(mesh, classification, result):
    return rasterize_surfaces(mesh, classification, result.origin, result.floor.shape, result.cell)


def test_steep_protrusion_is_recovered_at_expected_shape_on_an_incline():
    mesh, classification = inclined_scene()
    # Almost all steep pyramid sides lack an originally classified floor role;
    # a few triangles crossing the summit/ridges have flatter average normals.
    inside = ((abs(mesh.face_centers[:, 0]) < 0.4) & (abs(mesh.face_centers[:, 1]) < 0.3)
              & (mesh.face_centers[:, 2] < 2))
    assert classification.floor[inside].mean() < 0.10
    result = detect_mesh_candidates(mesh, classification)
    pieces = [Polygon(f.points) for f in result.features if f.kind in ('breakdown', 'rubble')]
    assert pieces
    actual = unary_union(pieces)
    # Analytic horizontal projection where the pyramid exceeds 0.12 m relief.
    scale = 1 - 0.12 / 0.7
    expected = box(-0.45 * scale, -0.35 * scale, 0.45 * scale, 0.35 * scale)
    assert actual.intersection(expected).area / actual.union(expected).area > 0.75
    assert result.stats['candidate_support']['recovered_supported_cells'] > 0
    assert all(f.evidence['status'] == 'candidate' for f in result.features)


def test_measurement_support_and_input_roles_are_unchanged():
    mesh, classification = inclined_scene()
    floor_before, ceiling_before = classification.floor.copy(), classification.ceiling.copy()
    result = detect_mesh_candidates(mesh, classification)
    before = original_raster(mesh, classification, result)
    np.testing.assert_array_equal(classification.floor, floor_before)
    np.testing.assert_array_equal(classification.ceiling, ceiling_before)
    for field in ('floor', 'ceiling', 'floor_support', 'ceiling_support'):
        np.testing.assert_array_equal(getattr(result, field), getattr(before, field))
    assert result.stats['floor_support_model_m2'] == before.floor_support.sum() * result.cell ** 2
    assert result.stats['candidate_support_model_m2'] > result.stats['floor_support_model_m2']


@pytest.mark.parametrize('kind', ['flat', 'roof-only', 'overhang', 'stacked', 'sharp-step'])
def test_flat_incline_unknown_layers_and_open_sharp_step_are_not_blocks(kind):
    mesh, classification = inclined_scene(kind)
    result = detect_mesh_candidates(mesh, classification)
    assert not [f for f in result.features if f.kind in ('breakdown', 'rubble')]
    assert result.stats['candidate_support']['recovered_supported_cells'] == 0
    if kind in ('roof-only', 'stacked'):
        assert not result.floor_support.any()
    if kind == 'sharp-step':
        assert result.stats['open_bounding_edge_omissions'] > 0
        assert any(f.kind == 'floor-change' for f in result.features)


def test_recovery_needs_separately_classified_roof_at_each_cell():
    mesh, classification = inclined_scene()
    classification.ceiling[:] = False
    result = detect_mesh_candidates(mesh, classification)
    assert result.stats['candidate_support']['recovered_supported_cells'] == 0
    assert result.stats['candidate_support_model_m2'] == result.stats['floor_support_model_m2']


def test_recovery_query_budget_fails_closed():
    mesh, classification = inclined_scene()
    result = detect_mesh_candidates(mesh, classification)
    raster = original_raster(mesh, classification, result)
    support = recover_candidate_surface(mesh, classification, raster, result.origin,
                                        raster.floor.shape, result.cell, max_intersection_pairs=1)
    assert support.stats['unqueried_faces'] > 0
    assert not support.recovered.any()
    np.testing.assert_array_equal(support.support, raster.floor_support)
    np.testing.assert_array_equal(support.faces, classification.floor)


def test_recovery_cannot_expand_beyond_original_anchor_distance():
    mesh, classification = inclined_scene()
    result = detect_mesh_candidates(mesh, classification)
    raster = original_raster(mesh, classification, result)
    support = recover_candidate_surface(mesh, classification, raster, result.origin,
                                        raster.floor.shape, result.cell, max_anchor_distance=0.01)
    assert not support.recovered.any()
    np.testing.assert_array_equal(support.support, raster.floor_support)


def test_recovered_geometry_is_independent_of_face_winding():
    mesh, classification = inclined_scene()
    expected = detect_mesh_candidates(mesh, classification)
    reversed_mesh = mesh_from_arrays(mesh.vertices, mesh.faces[:, ::-1])
    actual = detect_mesh_candidates(reversed_mesh, classify_surfaces(reversed_mesh))
    expected_shape = unary_union([Polygon(f.points) for f in expected.features if f.kind == 'breakdown'])
    actual_shape = unary_union([Polygon(f.points) for f in actual.features if f.kind == 'breakdown'])
    assert expected_shape.symmetric_difference(actual_shape).area < 1e-10
    assert expected.stats['candidate_support_model_m2'] == actual.stats['candidate_support_model_m2']


def test_triangle_soup_does_not_create_unsupported_connectivity():
    mesh, _ = inclined_scene()
    vertices = mesh.vertices[mesh.faces].reshape(-1, 3)
    soup = mesh_from_arrays(vertices, np.arange(len(vertices)).reshape(-1, 3))
    result = detect_mesh_candidates(soup, classify_surfaces(soup))
    assert result.stats['candidate_support']['recovered_supported_cells'] == 0
