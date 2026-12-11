"""Point cloud loading. Everything becomes an (N, 3) float64 numpy array in meters."""
from __future__ import annotations

from pathlib import Path

import numpy as np

MAX_INPUT_POINTS = 20_000_000


def _point_array(pts):
    pts = np.asarray(pts)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
        raise ValueError('point cloud must be a nonempty (N, 3) array')
    if not np.issubdtype(pts.dtype, np.number) or np.iscomplexobj(pts):
        raise ValueError('point cloud must contain real numeric coordinates')
    for start in range(0, len(pts), 250_000):
        if not np.isfinite(pts[start:start + 250_000]).all():
            raise ValueError('point cloud contains non-finite coordinates')
    return pts


def _sample_indices(count, limit):
    # One random index per equal-sized stratum. Memory scales with the output,
    # unlike an unbounded permutation of every point in a very large file.
    return np.floor((np.arange(limit) + np.random.default_rng(0).random(limit)) * (count / limit)).astype(np.int64)


def load_points(path: str | Path, max_points: int | None = None) -> np.ndarray:
    """Load .las/.laz/.ply/.pcd/.xyz/.csv/.npy into an (N,3) array.

    LAS/LAZ is read in chunks and NPY is memory-mapped. Other formats are capped
    at 256 MiB on disk before their native reader is invoked. Source coordinates
    are nominal metres; this loader does not establish physical calibration.
    """
    path = Path(path)
    if max_points is not None and (isinstance(max_points, bool) or not isinstance(max_points, int)
                                   or not 1 <= max_points <= MAX_INPUT_POINTS):
        raise ValueError('max_points must be an integer between 1 and 20000000')
    suf = path.suffix.lower()
    if suf in (".las", ".laz"):
        import laspy

        with laspy.open(path) as f:
            total = f.header.point_count
            if not total:
                raise ValueError('point cloud is empty')
            if max_points is None and total > MAX_INPUT_POINTS:
                raise ValueError('cloud exceeds 20000000 points; supply max_points')
            count = min(total, max_points or total)
            selected = _sample_indices(total, count) if count < total else None
            pts = np.empty((count, 3), dtype=np.float64)
            start, written = 0, 0
            for chunk in f.chunk_iterator(250_000):
                block = _point_array(np.column_stack([chunk.x, chunk.y, chunk.z]))
                end = start + len(block)
                indices = (selected[np.searchsorted(selected, start):np.searchsorted(selected, end)] - start
                           if selected is not None else slice(None))
                chosen = block[indices]
                pts[written:written + len(chosen)] = chosen
                written += len(chosen)
                start = end
            if start != total or written != count:
                raise ValueError('LAS point count does not match the data read')
    elif suf in (".ply", ".pcd", ".xyz", ".pts"):
        if path.stat().st_size > 256 * 1024 * 1024:
            raise ValueError('non-streamed point file exceeds 256 MiB; convert to LAS or NPY first')
        import open3d as o3d

        pcd = o3d.io.read_point_cloud(str(path))
        pts = np.asarray(pcd.points, dtype=np.float64)
    elif suf in (".glb", ".gltf", ".obj", ".stl"):
        pts = load_mesh_as_points(path, max_points=max_points or 500_000)
    elif suf == ".npy":
        pts = np.load(path, mmap_mode='r', allow_pickle=False)
    elif suf in (".csv", ".txt"):
        if path.stat().st_size > 256 * 1024 * 1024:
            raise ValueError('text point file exceeds 256 MiB; convert to LAS or NPY first')
        pts = np.loadtxt(path, delimiter=",", usecols=(0, 1, 2)).astype(np.float64)
    else:
        raise ValueError(f"unsupported point cloud format: {suf}")

    pts = _point_array(pts)
    if max_points is not None and len(pts) > max_points:
        pts = pts[_sample_indices(len(pts), max_points)]
    if len(pts) > MAX_INPUT_POINTS:
        raise ValueError('cloud exceeds 20000000 points; supply max_points')
    return np.asarray(pts, dtype=np.float64)


def load_mesh_as_points(path: str | Path, density: float = 400.0, y_up: bool | None = None,
                        max_points: int = 500_000) -> np.ndarray:
    """Sample a mesh (phone-LiDAR GLB/OBJ/STL export) into a point cloud, area-weighted.

    density: points per square metre of surface (400 = one point per 5 cm).
    y_up: glTF is Y-up by specification, so GLB/GLTF default to True and are rotated to Z-up
    (x, y, z) -> (x, -z, y). OBJ/STL have no convention; pass y_up explicitly if needed.
    """
    from .mesh_geometry import load_mesh, sample_mesh_surface
    if not np.isfinite(density) or density <= 0:
        raise ValueError('density must be finite and positive')
    if isinstance(max_points, bool) or not isinstance(max_points, int) or not 1 <= max_points <= MAX_INPUT_POINTS:
        raise ValueError('max_points must be an integer between 1 and 20000000')
    mesh = load_mesh(path, y_up=y_up)
    n = min(max_points, 2_000_000, max(10_000, int(mesh.face_areas.sum() * density)))
    return sample_mesh_surface(mesh, n, seed=0)[0]


def save_points(path: str | Path, pts: np.ndarray) -> None:
    path = Path(path)
    suf = path.suffix.lower()
    if suf == ".ply":
        import open3d as o3d

        pcd = o3d.geometry.PointCloud()
        pcd.points = o3d.utility.Vector3dVector(pts)
        o3d.io.write_point_cloud(str(path), pcd)
    elif suf == ".las":
        import laspy

        header = laspy.LasHeader(point_format=0, version="1.2")
        header.offsets = pts.min(axis=0)
        header.scales = np.array([0.001, 0.001, 0.001])
        las = laspy.LasData(header)
        las.x, las.y, las.z = pts[:, 0], pts[:, 1], pts[:, 2]
        las.write(str(path))
    elif suf == ".npy":
        np.save(path, pts)
    else:
        raise ValueError(f"unsupported output format: {suf}")


def voxel_downsample(pts: np.ndarray, voxel: float) -> np.ndarray:
    """Keep one averaged point per voxel. Pure numpy, no Open3D dependency."""
    pts = _point_array(pts)
    if not np.isfinite(voxel) or voxel <= 0:
        raise ValueError('voxel must be finite and positive')
    coords = pts / voxel
    if not np.isfinite(coords).all() or np.abs(coords).max() >= np.iinfo(np.int64).max:
        raise ValueError('coordinate extent exceeds voxel indexing range')
    keys = np.floor(coords).astype(np.int64)
    _, inv, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    sums = np.zeros((len(counts), 3))
    np.add.at(sums, inv, pts)
    return sums / counts[:, None]
