"""Recentring must preserve each station's cross-section plane.

Analytic wall rings isolate the correction from reconstruction/skeletonization.
These checks do not establish that inferred cave geometry is accurate.
"""
import numpy as np
import pytest

from cavemap.centerline import recenter


@pytest.mark.parametrize('angle', [0., .4, 1.1])
def test_skew_section_box_centre_cannot_move_a_station_along_its_tangent(angle):
    # A triangle on x+y+z=0 has an XYZ bounding-box midpoint at (-.5,-.5,-.5).
    # Using that midpoint directly used to shift every station .866 m along
    # the passage, despite the wall samples lying in the correct slice plane.
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0.],
                         [np.sin(angle), np.cos(angle), 0.], [0., 0., 1.]])
    tangent = rotation @ (np.ones(3) / np.sqrt(3))
    origin = np.array([50., -20., 10.])
    path = origin + np.arange(-4, 5)[:, None] * tangent
    corners = np.array([[-2., 1., 1.], [1., -2., 1.], [1., 1., -2.]]) @ rotation.T
    ring = np.vstack([a + np.linspace(0., 1., 31, endpoint=False)[:, None] * (b-a)
                      for a, b in zip(corners, np.roll(corners, -1, axis=0))])
    cloud = np.vstack([origin + at * tangent + ring for at in np.arange(-6., 6.01, .1)])

    result = recenter(path, cloud, slab=.08, radius=4., iters=1, damping=1.)

    np.testing.assert_allclose((result-path) @ tangent, 0., atol=1e-10, rtol=0.)


@pytest.mark.parametrize('tangent', [[1., 0., 0.], [1., 2., 3.], [.1, -.3, 1.]])
def test_plane_constraint_keeps_a_supported_lateral_correction(tangent):
    tangent = np.asarray(tangent) / np.linalg.norm(tangent)
    u = np.cross(tangent, [0., 1., 0.]); u /= np.linalg.norm(u)
    v = np.cross(tangent, u)
    origin = np.array([100., 30., -10.])
    path = origin + np.arange(-4., 5.)[:, None] * tangent
    expected = 1.2*u - .7*v
    angle = np.linspace(0., 2*np.pi, 128, endpoint=False)
    ring = expected + 3*np.cos(angle)[:, None]*u + 2*np.sin(angle)[:, None]*v
    cloud = np.vstack([origin + at*tangent + ring for at in np.arange(-6., 6.01, .1)])

    result = recenter(path, cloud, slab=.08, radius=6., iters=1, damping=1.)

    np.testing.assert_allclose(result-path, np.broadcast_to(expected, path.shape), atol=1e-10, rtol=0.)
    np.testing.assert_allclose((result-path) @ tangent, 0., atol=1e-10, rtol=0.)
