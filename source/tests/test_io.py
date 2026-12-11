import numpy as np
import pytest
import laspy

from cavemap.io import load_points, voxel_downsample


@pytest.mark.parametrize('points', [np.empty((0, 3)), np.zeros((2, 2)), np.array([[0, np.nan, 1]]),
                                    np.array([[0, np.inf, 1]]), np.array([['x', 'y', 'z']])])
def test_invalid_npy_inputs_rejected(tmp_path, points):
    file = tmp_path / 'bad.npy'
    np.save(file, points)
    with pytest.raises(ValueError): load_points(file, max_points=1)


def test_npy_sampling_is_bounded_deterministic_and_checks_unsampled_rows(tmp_path):
    path = tmp_path / 'points.npy'
    points = np.arange(30000, dtype=float).reshape(-1, 3)
    np.save(path, points)
    first = load_points(path, max_points=101)
    np.testing.assert_array_equal(first, load_points(path, max_points=101))
    assert first.shape == (101, 3)
    assert len(np.unique(first[:, 0])) == 101
    points[0, 0] = np.nan
    np.save(path, points)
    with pytest.raises(ValueError, match='non-finite'): load_points(path, max_points=1)


def test_las_chunk_sampling_preserves_scaled_coordinates(tmp_path, monkeypatch):
    path = tmp_path / 'sample.las'
    header = laspy.LasHeader(point_format=0, version='1.2')
    header.scales = [0.001, 0.001, 0.001]
    header.offsets = [500000., 800000., 10.]
    las = laspy.LasData(header)
    x = np.arange(250123) * .01 + header.offsets[0]
    las.x, las.y, las.z = x, x + 1, x - 1
    las.write(path)
    def forbidden(*args, **kwargs):
        raise AssertionError('full LAS read would bypass streaming limit')
    monkeypatch.setattr(laspy.LasReader, 'read', forbidden)
    actual = load_points(path, max_points=57)
    assert actual.shape == (57, 3)
    np.testing.assert_allclose(actual[:, 1] - actual[:, 0], 1, atol=1e-7)
    np.testing.assert_allclose(actual[:, 0] - actual[:, 2], 1, atol=1e-7)
    assert actual[-1, 0] > x[-1] - 50


@pytest.mark.parametrize('voxel', [0, -1, float('nan'), float('inf')])
def test_bad_downsampling_resolution_rejected(voxel):
    with pytest.raises(ValueError): voxel_downsample(np.ones((3, 3)), voxel)


def test_mesh_sampling_capped_before_allocation_even_with_large_cloud_limit(monkeypatch):
    from types import SimpleNamespace
    from cavemap import mesh_geometry
    from cavemap.io import load_mesh_as_points
    monkeypatch.setattr(mesh_geometry, 'load_mesh', lambda *a, **k: SimpleNamespace(face_areas=np.array([1e6])))
    def sample(mesh, count, seed):
        assert count == 2_000_000
        return np.zeros((1, 3)), np.array([0])
    monkeypatch.setattr(mesh_geometry, 'sample_mesh_surface', sample)
    load_mesh_as_points('large.glb', max_points=8_000_000)
