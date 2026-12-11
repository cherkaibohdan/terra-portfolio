import numpy as np
import pytest

from cavemap.register import icp_polyline, umeyama

ROLL90 = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)  # 90 deg about x


def test_planar_controls_fit_and_recover_held_out_point():
    src = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 1, 0]], float)
    dst = 1.03 * src @ ROLL90.T + [5, -2, 1]
    T = umeyama(src, dst)
    assert T.rms < 1e-9 and abs(T.s - 1.03) < 1e-9
    assert np.allclose(T.apply(np.array([[3.0, 2.0, 0.0]])), 1.03 * np.array([3, 0, 2.0]) + [5, -2, 1])


@pytest.mark.parametrize("src, dst, msg", [
    ([[0, 0, 0], [1, 0, 0]], [[0, 0, 0], [1, 0, 0]], "at least 3"),
    ([[0, 0, 0], [1, 0, 0], [2, 0, 0]], [[0, 0, 0], [1, 0, 0], [2, 0, 0]], "collinear"),
    ([[0, 0, 0], [1, 0, 0], [2, 0.001, 0]], [[0, 0, 0], [1, 0, 0], [2, 0.001, 0]], "collinear"),
    ([[0, 0, 0], [0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [0, 0, 0], [1, 0, 0], [0, 1, 0]], "repeated"),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[1, 1, 1]] * 3, "repeated"),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [1, 0, 0], [0, 1, 0.1], [0, 0, 1]], "arrays"),
    ([[0, 0, 0], [1, 0, 0], [0, np.nan, 0]], [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "non-finite"),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [1, 0, 0], [0, np.inf, 0]], "non-finite"),
])
def test_umeyama_rejects_degenerate_controls(src, dst, msg):
    with pytest.raises(ValueError, match=msg):
        umeyama(np.array(src, float), np.array(dst, float))


def test_collinear_roll_case_from_review_is_rejected():
    src = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    with pytest.raises(ValueError, match="collinear"):
        umeyama(src, src @ ROLL90.T)


def test_icp_identical_straight_lines_does_not_assert():
    line = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    T = icp_polyline(line, line)
    assert T.rms < 1e-6


def test_icp_translated_polyline():
    line = np.array([[0, 0, 0], [10, 0, 0], [15, 6, 1], [20, 6, 2]], float)
    T = icp_polyline(line, line + [3, -1, 0.5])
    assert T.rms < 1e-3
    assert np.allclose(T.t, [3, -1, 0.5], atol=1e-2)


def test_icp_too_few_correspondences_raises_value_error():
    line = np.array([[0, 0, 0], [0.1, 0, 0]], float)
    with pytest.raises(ValueError, match="need at least 3"):
        icp_polyline(line, line)


def test_icp_rejects_non_finite():
    with pytest.raises(ValueError):
        icp_polyline(np.array([[0, 0, 0], [np.nan, 0, 0]]), np.array([[0, 0, 0], [1, 0, 0]], float))


@pytest.mark.parametrize("value", [0, -1, np.nan, np.inf, 1.1])
def test_cannot_disable_collinear_rejection_with_invalid_threshold(value):
    line = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    with pytest.raises(ValueError, match="min_spread_ratio"):
        umeyama(line, line, min_spread_ratio=value)


@pytest.mark.parametrize("kwargs", [{"step": 0}, {"step": np.nan}, {"iters": 0}, {"iters": 1.5}, {"min_corr": 1}])
def test_invalid_icp_settings_fail(kwargs):
    line = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    with pytest.raises(ValueError):
        icp_polyline(line, line, **kwargs)


def test_collapsed_icp_line_is_not_a_perfect_alignment():
    line = np.zeros((3, 3))
    with pytest.raises(ValueError, match="extent"):
        icp_polyline(line, line)
