"""Point-cloud area must distinguish sampled support from invented closure."""
import numpy as np
import pytest

from cavemap.sections import cross_sections, plan_walls


CENTERLINE = np.array([[-1., 0, 0], [0, 0, 0], [1, 0, 0]])


def ellipse(n=360, keep=None, offset=None):
    theta = np.linspace(0, 2 * np.pi, n, endpoint=False)
    if keep is not None:
        theta = theta[keep(theta)]
    points = np.column_stack([np.zeros(len(theta)), 2 * np.cos(theta), np.sin(theta)])
    return points if offset is None else points + offset


def section(points, **kwargs):
    result = cross_sections(points, CENTERLINE, **kwargs)
    assert len(result) == 1
    assert result[0].station == 1
    return result[0]


def test_dense_ellipse_has_analytic_area_not_boundary_pixel_count():
    observed = section(ellipse())
    assert observed.area == pytest.approx(2 * np.pi, rel=0.001)
    assert observed.width == pytest.approx(4, rel=0.002)
    assert observed.height == pytest.approx(2, rel=0.002)
    assert observed.area_status == "estimated"
    assert observed.max_boundary_gap_m < 0.1
    np.testing.assert_array_equal(observed.boundary2d[0], observed.boundary2d[-1])
    assert any("unverified" in w for w in observed.warnings)
    assert any("not clearance" in w for w in observed.warnings)


def test_area_does_not_depend_on_raster_origin_or_padding():
    offset = np.array([20000, -50000, 10000.])
    observed = cross_sections(ellipse() + offset, CENTERLINE + offset)[0]
    assert observed.area == pytest.approx(2 * np.pi, rel=0.001)


@pytest.mark.parametrize("n", [10, 24, 48, 72])
def test_sparse_complete_ellipse_does_not_get_plausible_area(n):
    observed = section(ellipse(n))
    assert observed.area is None
    assert observed.area_status == "unavailable"
    assert observed.boundary2d is None
    assert len(observed.local2d) == n


@pytest.mark.parametrize("start", [0., 0.7, 3.0, 5.8])
def test_dense_ellipse_with_missing_arc_never_closes_it(start):
    observed = section(ellipse(720, keep=lambda a: (a - start) % (2 * np.pi) > 0.15))
    assert observed.area is None
    assert observed.boundary2d is None
    assert any("unavailable" in w for w in observed.warnings)


def test_missing_samples_below_cell_resolution_still_suppress_area():
    # Eight missing vertices make a <10cm gap, much larger than local sampling.
    observed = section(ellipse(1440, keep=lambda a: (a < 1.0) | (a > 1.035)))
    assert observed.max_boundary_gap_m < 0.1
    assert observed.area is None
    assert any("missing surface" in w for w in observed.warnings)


def test_two_neighbouring_passages_are_not_joined_or_silently_removed():
    points = np.vstack([ellipse(720), ellipse(720, offset=[0, 8, 0])])
    observed = section(points)
    assert len(observed.local2d) == len(points)
    assert observed.area is None
    assert observed.boundary2d is None


def test_nested_surfaces_with_small_offset_are_ambiguous():
    angle = np.arange(720) * 2 * np.pi / 720
    radius = np.where(np.arange(720) % 2, 1.0, 1.03)
    points = np.column_stack([np.zeros(len(angle)), radius * np.cos(angle), radius * np.sin(angle)])
    observed = section(points)
    assert observed.max_boundary_gap_m < 0.1
    assert observed.area is None
    assert any("Multiple radial" in w for w in observed.warnings)


def test_a_nearby_outlier_does_not_discard_the_actual_walls():
    points = np.vstack([ellipse(720) * [1, 2, 4], [0, 0.01, 0]])
    observed = section(points)
    assert len(observed.local2d) == 721
    assert observed.width > 7.9
    assert observed.height > 7.9
    assert observed.area is None


def test_duplicate_samples_do_not_manufacture_dense_support():
    observed = section(np.repeat(ellipse(24), 100, axis=0))
    assert observed.area is None


def test_dense_duplicate_samples_leave_area_unchanged():
    observed = section(np.repeat(ellipse(), 3, axis=0))
    assert observed.area == pytest.approx(2 * np.pi, rel=0.001)


def test_search_boundary_suppresses_area_even_for_complete_samples():
    observed = section(ellipse(), max_radius=2.05)
    assert observed.area is None
    assert any("search-radius" in w for w in observed.warnings)


def test_station_outside_observed_cavity_does_not_get_area():
    observed = section(ellipse(720, offset=[0, 3, 0]))
    assert observed.area is None


def test_vertical_tangent_has_finite_orthonormal_frame():
    angle = np.arange(720) * 2 * np.pi / 720
    points = np.column_stack([2 * np.cos(angle), np.sin(angle), np.zeros(len(angle))])
    stations = np.array([[0., 0, -1], [0, 0, 0], [0, 0, 1]])
    observed = cross_sections(points, stations)[0]
    axes = np.vstack([observed.tangent, observed.right, observed.up])
    np.testing.assert_allclose(axes @ axes.T, np.eye(3), atol=1e-12)
    assert observed.area == pytest.approx(2 * np.pi, rel=0.001)


@pytest.mark.parametrize("kwargs", [{"slab": 0}, {"cell": 0}, {"cell": np.nan},
                                    {"max_radius": -1}, {"slab": np.inf}])
def test_invalid_parameters_fail_before_spatial_allocation(kwargs):
    with pytest.raises(ValueError, match="finite and positive"):
        cross_sections(ellipse(), CENTERLINE, **kwargs)


@pytest.mark.parametrize("points,stations", [(np.zeros((0, 3)), CENTERLINE),
    (np.zeros((10, 2)), CENTERLINE), (np.full((10, 3), np.nan), CENTERLINE),
    (ellipse(), np.zeros((1, 3))), (ellipse(), np.zeros((3, 3))),
    (ellipse(), np.array([[0., 0, 0], [1, 0, 0], [0, 0, 0]]))])
def test_invalid_geometry_is_rejected(points, stations):
    with pytest.raises(ValueError):
        cross_sections(points, stations)


def test_no_supported_stations_and_empty_walls_have_consistent_shapes():
    assert cross_sections(ellipse(9), CENTERLINE) == []
    left, right = plan_walls([])
    assert left.shape == right.shape == (0, 2)
