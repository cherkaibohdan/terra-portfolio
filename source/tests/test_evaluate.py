"""Analytic metric regressions, especially missing branches and false legs."""
import numpy as np
import pytest

from cavemap.evaluate import centerline_error, dimension_error


def line(a=0., b=10., y=0.):
    return np.array([[a, y, 0.], [b, y, 0.]])


def test_identical_geometry_with_different_stations_has_zero_distance():
    estimated = np.array([[0., 0, 0], [0.37, 0, 0], [7.29, 0, 0], [10, 0, 0]])
    observed = centerline_error(estimated, line())
    assert observed["symmetric_mean_dist_m"] == pytest.approx(0, abs=1e-12)
    assert observed["symmetric_max_dist_m"] == pytest.approx(0, abs=1e-12)
    assert observed["length_error_pct"] == pytest.approx(0)
    assert observed["est_coverage_pct_within_1m"] == observed["ref_coverage_pct_within_1m"] == 100


def test_parallel_lines_report_exact_offset_in_both_directions():
    observed = centerline_error(line(y=2), line())
    for name in ("mean_dist_m", "p95_dist_m", "max_dist_m", "ref_mean_dist_m",
                 "ref_p95_dist_m", "ref_max_dist_m", "symmetric_mean_dist_m",
                 "symmetric_p95_dist_m", "symmetric_max_dist_m"):
        assert observed[name] == pytest.approx(2)
    assert observed["ref_coverage_pct_within_1m"] == observed["est_coverage_pct_within_1m"] == 0


def test_branch_list_never_invents_a_connecting_leg_across_empty_gap():
    observed = centerline_error([line(0, 1), line(9, 10)], line(4, 6))
    assert observed["est_length_m"] == pytest.approx(2)
    assert observed["ref_length_m"] == pytest.approx(2)
    assert observed["ref_coverage_pct_within_1m"] == 0
    assert observed["ref_mean_dist_m"] == pytest.approx(3.5)
    assert observed["ref_max_dist_m"] == pytest.approx(4)


def test_reference_can_be_ragged_list_and_branch_order_cannot_change_metrics():
    branches = [line(0, 1), np.array([[9., 0, 0], [9.3, 0, 0], [10, 0, 0]])]
    observed = centerline_error(branches, branches)
    reversed_result = centerline_error([p[::-1] for p in branches[::-1]], branches)
    assert observed["est_length_m"] == pytest.approx(2)
    assert observed["symmetric_max_dist_m"] == pytest.approx(0, abs=1e-12)
    for name in observed:
        assert observed[name] == pytest.approx(reversed_result[name], abs=1e-12)


def test_missing_long_branch_is_not_hidden_by_perfect_estimate_precision():
    estimated = line(0, 10)
    reference = [line(0, 10), line(0, 90, y=10)]
    observed = centerline_error(estimated, reference)
    assert observed["mean_dist_m"] == pytest.approx(0, abs=1e-12)
    assert observed["est_coverage_pct_within_1m"] == 100
    assert observed["ref_coverage_pct_within_1m"] == pytest.approx(10)
    assert observed["ref_mean_dist_m"] > 10
    assert observed["symmetric_mean_dist_m"] > 5
    assert observed["length_error_pct"] == pytest.approx(-90)


def test_coverage_is_length_weighted_not_station_count_weighted():
    # Many short reference branches inside support must not swamp a long omission.
    reference = [line(x, x + 0.1) for x in np.arange(0., 1., 0.1)] + [line(0, 9, y=5)]
    observed = centerline_error(line(0, 1), reference)
    assert observed["ref_coverage_pct_within_1m"] == pytest.approx(10)


def test_symmetric_metrics_are_invariant_when_estimate_and_reference_swap():
    a, b = [line(0, 2), line(8, 10)], line(0, 10)
    forward, reverse = centerline_error(a, b), centerline_error(b, a)
    for name in ("symmetric_mean_dist_m", "symmetric_p95_dist_m", "symmetric_max_dist_m"):
        assert forward[name] == pytest.approx(reverse[name])
    assert forward["ref_coverage_pct_within_1m"] == pytest.approx(reverse["est_coverage_pct_within_1m"])


def test_coverage_includes_exact_one_metre_boundary():
    observed = centerline_error(line(y=1), line())
    assert observed["est_coverage_pct_within_1m"] == observed["ref_coverage_pct_within_1m"] == 100


def test_repeated_station_does_not_change_geometry_or_length():
    observed = centerline_error(np.array([[0., 0, 0], [0, 0, 0], [10, 0, 0]]), line())
    assert observed["est_length_m"] == pytest.approx(10)
    assert observed["symmetric_max_dist_m"] == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize("bad", [[], np.empty((0, 3)), np.zeros((1, 3)), np.zeros((2, 2)),
                                 np.zeros((2, 3)), np.full((2, 3), np.nan),
                                 np.full((2, 3), np.inf), [line(), np.zeros((1, 3))]])
def test_invalid_geometry_fails_instead_of_reporting_nan_or_partial_metrics(bad):
    with pytest.raises(ValueError):
        centerline_error(bad, line())
    with pytest.raises(ValueError):
        centerline_error(line(), bad)


@pytest.mark.parametrize("kwargs", [{"sample_step": 0}, {"sample_step": np.nan},
    {"max_samples": 1}, {"max_samples": 2.5}, {"max_samples": True},
    {"sample_step": 1e-20}, {"max_samples": 10}])
def test_invalid_or_excessive_sampling_fails_before_allocation(kwargs):
    with pytest.raises(ValueError):
        centerline_error(line(), line(), **kwargs)


def test_dimension_errors_match_analytic_known_values():
    observed = dimension_error(line(), np.array([2., 6.]), line(), np.array([4., 4.]))
    assert observed["mean_abs_err_m"] == 2
    assert observed["mean_rel_err_pct"] == observed["p95_rel_err_pct"] == 50


@pytest.mark.parametrize("values", [[0, 1], [-1, 1], [np.nan, 1], [np.inf, 1], [1], [[1], [2]]])
def test_dimension_comparison_rejects_missing_nonpositive_and_mismatched_values(values):
    with pytest.raises(ValueError):
        dimension_error(line(), values, line(), [1, 1])
    with pytest.raises(ValueError):
        dimension_error(line(), [1, 1], line(), values)
