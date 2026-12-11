"""Analytic geometry fixtures; no private scans or hand-drafted references."""
import numpy as np
import pytest

from cavemap.mesh_sections import profile_mesh, sections_along_axis, slice_mesh


def tube(ring, length=4.0, caps=False, remove_side=None):
    """Extrude a known polygon in the YZ plane along X."""
    ring = np.asarray(ring, float)
    n = len(ring)
    vertices = np.vstack([np.column_stack([np.full(n, x), ring]) for x in (0, length)])
    faces = []
    for i in range(n):
        if i == remove_side:
            continue
        j = (i + 1) % n
        faces.extend([[i, j, n + j], [i, n + j, n + i]])
    if caps:
        for i in range(1, n - 1):
            faces.extend([[0, i + 1, i], [n, n + i, n + i + 1]])
    return vertices, np.asarray(faces)


RECTANGLE = np.array([[-2.0, -1.0], [2.0, -1.0], [2.0, 1.0], [-2.0, 1.0]])


def join_meshes(*meshes):
    vertices, faces, offset = [], [], 0
    for v, f in meshes:
        vertices.append(v)
        faces.append(f + offset)
        offset += len(v)
    return np.vstack(vertices), np.vstack(faces)


def test_rectangle_exact_dimensions_and_area():
    v, f = tube(RECTANGLE)
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert section.closed == [True]
    assert section.width == pytest.approx(4, abs=1e-10)
    assert section.height == pytest.approx(2, abs=1e-10)
    assert section.area == pytest.approx(8, abs=1e-10)
    assert section.warnings == []
    assert section.horizontal_axis == pytest.approx([0, 1, 0])
    assert section.vertical_axis == pytest.approx([0, 0, 1])


def test_circular_tube_matches_polygon_and_analytic_circle():
    angle = np.linspace(0, 2 * np.pi, 128, endpoint=False)
    v, f = tube(np.column_stack([2 * np.cos(angle), 2 * np.sin(angle)]))
    section = slice_mesh(v, f, [1.3, 0, 0], [1, 0, 0])
    assert section.width == pytest.approx(4, abs=1e-10)
    assert section.height == pytest.approx(4, abs=1e-10)
    polygon_area = 128 / 2 * 2**2 * np.sin(2 * np.pi / 128)
    assert section.area == pytest.approx(polygon_area, abs=1e-10)
    assert section.area == pytest.approx(4 * np.pi, rel=0.001)


def test_open_shell_stays_open_and_area_is_suppressed():
    v, f = tube(RECTANGLE, remove_side=3)
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert section.closed == [False]
    assert not np.allclose(section.polylines[0][0], section.polylines[0][-1])
    assert section.area is None
    assert any("Open section" in w for w in section.warnings)
    assert section.width == pytest.approx(4)


def test_disconnected_sections_are_not_bridged():
    first = tube(RECTANGLE)
    v2, f2 = tube(RECTANGLE)
    v, f = join_meshes(first, (v2 + [0, 10, 0], f2))
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert section.closed == [True, True]
    assert section.area == pytest.approx(16)
    assert all(np.ptp(line[:, 0]) == pytest.approx(4) for line in section.polylines)


def test_hole_area_uses_even_odd_nesting():
    v, f = join_meshes(tube(RECTANGLE), tube(RECTANGLE * 0.5))
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert len(section.polylines) == 2
    assert section.area == pytest.approx(8 - 2)


def test_open_component_suppresses_total_area_even_with_a_closed_loop():
    v2, f2 = tube(RECTANGLE, remove_side=1)
    v, f = join_meshes(tube(RECTANGLE), (v2 + [0, 10, 0], f2))
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert sorted(section.closed) == [False, True]
    assert section.area is None


@pytest.mark.parametrize("x", [0.0, 4.0])
def test_plane_on_cap_removes_internal_coplanar_diagonal(x):
    v, f = tube(RECTANGLE, caps=True)
    section = slice_mesh(v, f, [x, 0, 0], [1, 0, 0])
    assert section.closed == [True]
    assert section.area == pytest.approx(8)
    assert len(section.polylines[0]) == 5


def test_plane_through_exact_edges_and_vertices():
    v, f = tube(RECTANGLE, caps=True)
    # y + 2z = 0 runs through two opposite YZ corners, hence exact mesh edges.
    section = slice_mesh(v, f, [2, 0, 0], [0, 1, 2])
    assert section.closed == [True]
    assert section.area == pytest.approx(4 * np.sqrt(20))
    assert section.warnings == []


def test_triangle_vertex_tangency_does_not_fabricate_a_section():
    v = np.array([[0, 0, 0], [1, 1, 0], [1, 0, 1]], float)
    section = slice_mesh(v, [[0, 1, 2]], [0, 0, 0], [1, 0, 0])
    assert section.polylines == []
    assert section.area is None
    assert section.width is None


def test_small_real_gap_is_not_closed():
    # Leave a 2cm gap in one side: endpoints must stay separate.
    ring = np.vstack([RECTANGLE, [-2.0, -0.98]])
    v, f = tube(ring, remove_side=4)
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0], tolerance=1e-8)
    assert section.area is None
    assert not any(section.closed)


def test_winding_and_face_order_do_not_change_measurements():
    v, f = tube(RECTANGLE, caps=True)
    a = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    b = slice_mesh(v, f[::-1, ::-1], [2, 0, 0], [1, 0, 0])
    assert (a.width, a.height, a.area) == pytest.approx((b.width, b.height, b.area))
    assert all(np.allclose(x, y) for x, y in zip(a.polylines, b.polylines))


def test_translated_mesh_preserves_slice_measurements():
    v, f = tube(RECTANGLE)
    offset = np.array([12345, -23456, 34567])
    a = slice_mesh(v + offset, f, np.array([2, 0, 0]) + offset, [1, 0, 0])
    assert (a.width, a.height, a.area) == pytest.approx((4, 2, 8))


def test_shaft_profile_has_correct_vertical_extent():
    v, f = tube(RECTANGLE, length=8, caps=True)
    v = v[:, [1, 2, 0]]  # now a vertical 4 x 2 x 8 shaft
    profile = profile_mesh(v, f, heading_degrees=90)
    assert profile.width == pytest.approx(4)
    assert profile.height == pytest.approx(8)
    assert profile.closed == [True]
    assert profile.heading_degrees == 90
    assert not hasattr(profile, "area")


def test_profile_heading_changes_projected_width():
    v, f = tube(RECTANGLE, length=8, caps=True)
    east = profile_mesh(v, f, heading_degrees=90)
    north = profile_mesh(v, f, heading_degrees=0)
    assert east.width == pytest.approx(8)
    assert north.width == pytest.approx(4)
    assert east.height == north.height == pytest.approx(2)


def test_profile_does_not_bridge_disconnected_surface_projections():
    v2, f2 = tube(RECTANGLE, length=4, caps=True)
    v, f = join_meshes((v2, f2), (v2 + [10, 0, 0], f2))
    profile = profile_mesh(v, f, heading_degrees=90)
    assert len(profile.polylines) == 2
    assert profile.width == pytest.approx(14)
    assert all(np.ptp(line[:, 0]) == pytest.approx(4) for line in profile.polylines)


def test_principal_profile_heading_and_sections_are_explicitly_views():
    v, f = tube(RECTANGLE, length=10, caps=True)
    profile = profile_mesh(v, f)
    assert profile.heading_degrees == pytest.approx(90)
    assert any("Automatic principal" in w for w in profile.warnings)
    sections = sections_along_axis(v, f, count=3, heading_degrees=90)
    assert len(sections) == 3
    assert [s.origin[0] for s in sections] == pytest.approx([2.5, 5, 7.5])
    assert all(s.area == pytest.approx(8) for s in sections)


@pytest.mark.parametrize("kwargs", [{"normal": [0, 0, 0]}, {"origin": [np.nan, 0, 0]},
                                    {"horizontal_axis": [1, 0, 0]}, {"tolerance": 0}])
def test_invalid_plane_parameters_rejected(kwargs):
    v, f = tube(RECTANGLE)
    args = {"origin": [2, 0, 0], "normal": [1, 0, 0], **kwargs}
    with pytest.raises(ValueError):
        slice_mesh(v, f, **args)


def test_invalid_mesh_rejected():
    v, f = tube(RECTANGLE)
    with pytest.raises(ValueError, match="integers"):
        slice_mesh(v, f.astype(float), [2, 0, 0], [1, 0, 0])
    with pytest.raises(ValueError, match="outside"):
        slice_mesh(v, f + 1000, [2, 0, 0], [1, 0, 0])
    v[0, 0] = np.inf
    with pytest.raises(ValueError, match="non-finite"):
        slice_mesh(v, f, [2, 0, 0], [1, 0, 0])


def test_crossing_closed_loops_do_not_get_a_plausible_area():
    v2, f2 = tube(RECTANGLE)
    v, f = join_meshes(tube(RECTANGLE), (v2 + [0, 1, 0.5], f2))
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert all(section.closed)
    assert section.area is None
    assert any("Intersecting closed" in w for w in section.warnings)


def test_nonmanifold_slice_junction_is_retained_and_flagged():
    # Three independent panels meet along the same central line.
    v = np.array([[0, 0, 0], [4, 0, 0], [0, 2, 0], [4, 2, 0],
                  [0, -2, 0], [4, -2, 0], [0, 0, 2], [4, 0, 2]], float)
    f = np.array([[0, 1, 3], [0, 3, 2], [0, 1, 5], [0, 5, 4], [0, 1, 7], [0, 7, 6]])
    section = slice_mesh(v, f, [2, 0, 0], [1, 0, 0])
    assert len(section.polylines) == 3
    assert section.area is None
    assert any("Branching intersection" in w for w in section.warnings)
