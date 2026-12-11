"""Deterministic triangle raster tests, independent of area sampling."""
from types import SimpleNamespace

import numpy as np
import pytest

from cavemap.mesh_geometry import classify_surfaces, mesh_from_arrays
from cavemap.mesh_raster import rasterize_surfaces


def planes(heights=(0., 3.), *, slope=(0., 0.), diagonal=False):
    vertices, faces = [], []
    corners = np.array([[0, 0], [2, 0], [2, 2], [0, 2]], float)
    for height in heights:
        offset = len(vertices)
        vertices.extend(np.column_stack((corners, height + corners @ np.array(slope))))
        pattern = [[0, 1, 3], [1, 2, 3]] if diagonal else [[0, 1, 2], [0, 2, 3]]
        faces.extend(np.array(pattern) + offset)
    return mesh_from_arrays(vertices, faces)


def roles(floor, ceiling=None):
    floor = np.asarray(floor, dtype=bool)
    if ceiling is None:
        ceiling = np.zeros_like(floor)
    return SimpleNamespace(floor=floor, ceiling=np.asarray(ceiling, dtype=bool))


def raster(mesh, classification=None, **kwargs):
    if classification is None:
        classification = classify_surfaces(mesh)
    return rasterize_surfaces(mesh, classification, kwargs.pop('origin', [-0.5, -0.5]),
                              kwargs.pop('shape', (12, 12)), kwargs.pop('cell', 0.25), **kwargs)


def test_large_faces_resolve_every_covered_center_on_an_analytic_incline():
    mesh = planes(slope=(0.3, -0.2))
    result = raster(mesh)
    axis = -0.5 + (np.arange(12) + 0.5) * 0.25
    x, y = np.meshgrid(axis, axis, indexing='ij')
    inside = (x >= 0) & (x <= 2) & (y >= 0) & (y <= 2)
    assert np.array_equal(result.floor_support, inside)
    assert np.array_equal(result.ceiling_support, inside)
    assert np.allclose(result.floor[inside], (0.3*x - 0.2*y)[inside], atol=1e-12)
    assert np.allclose(result.ceiling[inside], (3 + 0.3*x - 0.2*y)[inside], atol=1e-12)
    assert np.isnan(result.floor[~inside]).all()
    assert not result.ambiguous.any()


def test_face_order_winding_and_planar_diagonal_leave_heights_unchanged():
    mesh = planes(slope=(0.3, -0.2))
    first = raster(mesh)
    reversed_mesh = mesh_from_arrays(mesh.vertices, mesh.faces[::-1, ::-1])
    for other in [raster(reversed_mesh), raster(planes(slope=(0.3, -0.2), diagonal=True))]:
        assert np.array_equal(first.floor_support, other.floor_support)
        assert np.array_equal(first.ceiling_support, other.ceiling_support)
        assert np.allclose(first.floor, other.floor, equal_nan=True, atol=1e-12)
        assert np.allclose(first.ceiling, other.ceiling, equal_nan=True, atol=1e-12)


def test_cell_centers_on_triangle_boundary_are_included_without_filling_other_cells():
    mesh = mesh_from_arrays([[0, 0, 1], [1, 0, 1], [0, 1, 1]], [[0, 1, 2]])
    result = raster(mesh, roles([True]), origin=[0, 0], shape=(2, 2), cell=0.5)
    assert np.array_equal(result.floor_support, [[True, True], [True, False]])
    assert np.isnan(result.floor[1, 1])
    assert not result.ceiling_support.any()


def test_partially_covered_cell_does_not_imply_center_support():
    mesh = mesh_from_arrays([[0, 0, 1], [0.1, 0, 1], [0, 0.1, 1]], [[0, 1, 2]])
    result = raster(mesh, roles([True]), origin=[0, 0], shape=(1, 1), cell=1)
    assert not result.floor_support.any()
    assert np.isnan(result.floor).all()
    assert result.stats['bounding_cell_pairs'] == 0


def test_conflicting_floor_levels_stay_unknown_instead_of_selecting_the_lowest():
    mesh = planes((0, 0.04, 3))
    result = raster(mesh, roles([True, True, True, True, False, False],
                                [False, False, False, False, True, True]))
    interior = np.s_[2:10, 2:10]
    assert result.floor_ambiguous[interior].all()
    assert not result.floor_support.any()
    assert np.isnan(result.floor).all()
    assert result.ceiling_support[interior].all()
    assert np.allclose(result.ceiling[interior], 3)


def test_duplicate_coplanar_hits_and_shared_edges_are_not_multiple_levels():
    mesh = planes((0, 0, 3))
    result = raster(mesh, roles([True, True, True, True, False, False],
                                [False, False, False, False, True, True]))
    assert result.floor_support.sum() == 64
    assert not result.floor_ambiguous.any()
    assert np.allclose(result.floor[result.floor_support], 0)


def test_conflicting_ceiling_levels_and_crossed_roles_are_explicit():
    overlapping = raster(planes((0, 2, 3)), roles([True, True, False, False, False, False],
                                               [False, False, True, True, True, True]))
    assert overlapping.ceiling_ambiguous.sum() == 64
    assert not overlapping.ceiling_support.any()
    crossed = raster(planes((0, 3)), roles([False, False, True, True], [True, True, False, False]))
    assert crossed.stats['crossed_role_cells'] == 64
    assert crossed.floor_ambiguous.sum() == crossed.ceiling_ambiguous.sum() == 64
    assert not crossed.floor_support.any() and not crossed.ceiling_support.any()


def test_actual_classification_of_raised_floor_field_preserves_heights_and_unknown_sides():
    axis = np.linspace(0, 2, 21)
    x, y = np.meshgrid(axis, axis, indexing='ij')
    height = np.where((x >= 0.7) & (x <= 1.3) & (y >= 0.7) & (y <= 1.3), 0.5, 0)
    vertices = np.column_stack((x.ravel(), y.ravel(), height.ravel()))
    faces = []
    for i in range(20):
        for j in range(20):
            a = i*21+j
            faces.extend([[a, a+21, a+22], [a, a+22, a+1]])
    roof = planes((3,))
    mesh = mesh_from_arrays(np.vstack([vertices, roof.vertices]),
                            np.vstack([faces, roof.faces + len(vertices)]))
    result = raster(mesh, origin=[0, 0], shape=(20, 20), cell=0.1)
    assert np.allclose(result.floor[8:12, 8:12], 0.5)
    assert np.allclose(result.floor[1:5, 1:5], 0)
    assert result.ceiling_support.all()
    # The actual classifier labels steep riser faces as walls, not floor.
    assert (~result.floor_support).any()


def test_pair_budget_is_enforced_before_allocating_output_grids(monkeypatch):
    mesh = planes()
    classification = classify_surfaces(mesh)
    def forbid_grid(*args, **kwargs):
        pytest.fail('output grid allocation happened before work-budget check')
    monkeypatch.setattr(np, 'full', forbid_grid)
    with pytest.raises(ValueError, match='max_intersections'):
        rasterize_surfaces(mesh, classification, [0, 0], (100, 100), 0.02,
                           max_intersections=100)


def test_tiny_xy_projection_is_omitted_without_division_by_zero():
    mesh = mesh_from_arrays([[0, 0, 0], [0, 1, 0], [0, 1, 1]], [[0, 1, 2]])
    result = raster(mesh, roles([True]))
    assert not result.floor_support.any()
    assert result.stats['tiny_projection_faces'] == 1


def test_no_selected_roles_and_out_of_grid_surfaces_stay_unknown():
    mesh = planes()
    empty = raster(mesh, roles([False]*4))
    assert not empty.floor_support.any() and not empty.ceiling_support.any()
    outside = raster(mesh, origin=[10, 10])
    assert not outside.floor_support.any() and not outside.ceiling_support.any()
    assert outside.stats['faces_without_bounding_cell_centers'] == 4


@pytest.mark.parametrize('kwargs', [
    {'origin': [np.nan, 0]}, {'origin': [0, 0, 0]}, {'shape': (2.5, 3)},
    {'shape': (True, 3)}, {'shape': (0, 3)}, {'shape': (2,)}, {'shape': 2},
    {'shape': (4_000_001, 1)}, {'cell': 0}, {'cell': np.nan},
    {'cell': 'bad'}, {'cell': True}, {'height_tolerance': 'bad'},
    {'max_intersections': 0}, {'max_intersections': 1.5},
    {'height_tolerance': -1}, {'height_tolerance': np.nan},
])
def test_invalid_grid_and_budget_inputs_fail(kwargs):
    with pytest.raises(ValueError):
        raster(planes(), **kwargs)


def test_invalid_geometry_and_role_masks_fail():
    mesh = planes()
    broken = SimpleNamespace(vertices=mesh.vertices.copy(), faces=mesh.faces)
    broken.vertices[0, 0] = np.nan
    with pytest.raises(ValueError, match='finite'):
        raster(broken, roles([True, True, False, False]))
    with pytest.raises(ValueError, match='boolean'):
        raster(mesh, SimpleNamespace(floor=np.ones(4), ceiling=np.zeros(4)))
    with pytest.raises(ValueError, match='matching faces'):
        raster(mesh, roles([True]))
    with pytest.raises(ValueError, match='simultaneously'):
        raster(mesh, roles([True]*4, [True]*4))


def test_grid_and_mesh_translation_preserve_relative_surface_geometry():
    mesh = planes(slope=(0.3, -0.2))
    moved = mesh_from_arrays(mesh.vertices + [1e6, -1e6, 20], mesh.faces)
    first = raster(mesh)
    second = raster(moved, origin=[1e6 - 0.5, -1e6 - 0.5])
    assert np.array_equal(first.floor_support, second.floor_support)
    assert np.allclose(first.floor + 20, second.floor, equal_nan=True, atol=1e-9)


def test_subtriangle_overhang_invalidates_apparently_paired_floor_and_roof():
    # Clean centroids of two large triangles lie outside a partial intermediate
    # deck. A raster center inside that deck must not inherit confident pairing.
    vertices, faces = [], []
    for height, width in ((0., 4.), (3., 4.), (1., 1.5)):
        offset = len(vertices)
        vertices.extend([[0, 0, height], [width, 0, height],
                         [width, 3, height], [0, 3, height]])
        faces.extend(np.array([[0, 1, 2], [0, 2, 3]]) + offset)
    mesh = mesh_from_arrays(vertices, faces)
    classification = classify_surfaces(mesh)
    assert classification.floor.any() and classification.ceiling.any()
    result = rasterize_surfaces(mesh, classification, [0, 0], (40, 30), .1)
    assert result.ambiguous[5, 1]  # ray at (.55, .15): actual heights 0, 1, 3
    assert not result.floor_support[5, 1] and not result.ceiling_support[5, 1]
    assert np.isnan(result.floor[5, 1]) and np.isnan(result.ceiling[5, 1])
    assert result.floor_support[35, 1] and result.ceiling_support[35, 1]
    assert result.stats['unclassified_layer_cells'] > 0


def test_unclassified_coplanar_duplicate_does_not_invent_an_extra_layer():
    mesh = planes((0., 3., 0.))
    result = raster(mesh, roles([True, True, False, False, False, False],
                                [False, False, True, True, False, False]))
    assert result.floor_support.sum() == 64
    assert result.ceiling_support.sum() == 64
    assert not result.ambiguous.any()
