"""Analytic geometry checks; success is shape recovery, not symbol count."""
from types import SimpleNamespace

import numpy as np
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from cavemap.mesh_symbols import detect_mesh_candidates


def terrain_fixture(kind='block'):
    x = np.linspace(-3, 3, 101)
    y = np.linspace(-2, 2, 69)
    X, Y = np.meshgrid(x, y, indexing='ij')
    Z = 0.15 * X if kind == 'slope' else np.zeros_like(X)
    if kind == 'block':
        Z = np.where((abs(X) < 0.5) & (abs(Y) < 0.4), 0.5, Z)
    vertices = np.column_stack((X.ravel(), Y.ravel(), Z.ravel()))
    faces = []
    for i in range(len(x) - 1):
        for j in range(len(y) - 1):
            a = i * len(y) + j
            faces.extend(((a, a + len(y), a + len(y) + 1), (a, a + len(y) + 1, a + 1)))
    faces = np.asarray(faces)
    centers = vertices[faces].mean(1)
    mesh = SimpleNamespace(vertices=vertices, faces=faces, face_centers=centers)
    classification = SimpleNamespace(floor=np.full(len(faces), kind != 'ceiling'),
                                     ceiling=np.full(len(faces), kind == 'ceiling'))
    return mesh, classification, centers, np.arange(len(faces))


def test_footprint_is_observed_block_and_repeatable():
    args = terrain_fixture()
    result = detect_mesh_candidates(*args, cell=0.08)
    rocks = [f for f in result.features if f.kind == 'breakdown']
    assert rocks
    observed = unary_union([Polygon(f.points) for f in rocks])
    truth = box(-0.5, -0.4, 0.5, 0.4)
    assert observed.intersection(truth).area / observed.union(truth).area >= 0.5
    assert np.linalg.norm(np.asarray(observed.centroid.coords)[0]) < 0.5
    repeat = detect_mesh_candidates(*args, cell=0.08)
    assert [f.id for f in result.features] == [f.id for f in repeat.features]
    assert all(np.array_equal(a.points, b.points) for a, b in zip(result.features, repeat.features))


def test_flat_floor_gentle_slope_and_ceiling_have_no_rocks():
    for kind in ('flat', 'slope', 'ceiling'):
        result = detect_mesh_candidates(*terrain_fixture(kind))
        assert not [f for f in result.features if f.kind in ('breakdown', 'rubble')], kind


def test_no_grid_allocation_beyond_budget():
    import pytest
    with pytest.raises(ValueError, match='raster exceeds'):
        detect_mesh_candidates(*terrain_fixture(), cell=0.001, max_grid_cells=1000)


def test_candidate_geometry_is_independent_of_random_surface_sampling():
    mesh, classification, points, faces = terrain_fixture()
    expected = detect_mesh_candidates(mesh, classification, points, faces)
    # Sparse, empty and shuffled compatibility samples must have no influence:
    # the observed triangles and exact raster are the geometric evidence.
    for selection in (slice(0, 0), slice(None, None, 200), slice(None, None, -1)):
        actual = detect_mesh_candidates(mesh, classification, points[selection], faces[selection])
        assert [f.id for f in actual.features] == [f.id for f in expected.features]
        for a, b in zip(actual.features, expected.features):
            np.testing.assert_array_equal(a.points, b.points)
            assert a.evidence == b.evidence
