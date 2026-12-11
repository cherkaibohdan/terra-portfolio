"""Synthetic checks for plan outlines: a low crawl, stability across cell sizes, and a vertical pit."""
import numpy as np

from cavemap.outline import plan_outlines


def _box_passage(length=8.0, width=1.5, height=0.6, spacing=0.04, seed=0):
    """Rectangular passage along x: floor z=0, roof z=height, walls at y=+-width/2 (surface samples)."""
    rng = np.random.default_rng(seed)
    def sheet(n):
        return rng.uniform(0, 1, (n, 2))
    nf = int(length * width / spacing ** 2); nw = int(length * height / spacing ** 2)
    u = sheet(nf); floor = np.column_stack([u[:, 0] * length, (u[:, 1] - 0.5) * width, np.zeros(nf)])
    u = sheet(nf); roof = np.column_stack([u[:, 0] * length, (u[:, 1] - 0.5) * width, np.full(nf, height)])
    walls = []
    for side in (-1, 1):
        u = sheet(nw); walls.append(np.column_stack([u[:, 0] * length, np.full(nw, side * width / 2), u[:, 1] * height]))
    return np.vstack([floor, roof] + walls) + rng.normal(0, 0.01, (2 * nf + 2 * nw, 3))


def _wall_width(po):
    P = max(po.walls, key=len)
    mid = np.abs(P[:, 0] - 4.0) < 1.0
    return P[mid, 1].max() - P[mid, 1].min()


def test_low_crawl_gets_walls():
    pts = _box_passage(height=0.6)
    po = plan_outlines(pts, cell=0.1)
    assert po.walls, "a 0.6 m crawl must get a wall outline"
    assert abs(po.stats["wall_area_m2"] - 8.0 * 1.5) / 12.0 < 0.2
    assert 1.3 <= _wall_width(po) <= 1.8
    assert po.stats["median_passage_headroom_m"] < 1.0
    # the fixed 0.4-1.6 m band slices through the roof of a 0.6 m crawl: that is the old failure mode
    fixed = plan_outlines(pts, cell=0.1, adaptive=False)
    assert fixed.stats["wall_area_m2"] < 0.5 * po.stats["wall_area_m2"]


def test_wall_area_stable_across_cell_sizes():
    for height in (0.6, 2.5):
        pts = _box_passage(height=height)
        areas = [plan_outlines(pts, cell=c).stats["wall_area_m2"] for c in (0.08, 0.10, 0.12)]
        assert (max(areas) - min(areas)) / np.mean(areas) < 0.2, (height, areas)


def test_vertical_pit_is_flagged_not_drawn():
    rng = np.random.default_rng(1)
    n = 60000
    th, zz = rng.uniform(0, 2 * np.pi, n), rng.uniform(0, 8, n)
    shaft = np.column_stack([1.2 * np.cos(th), 1.2 * np.sin(th), zz])
    r = 1.2 * np.sqrt(rng.uniform(0, 1, 4000)); a = rng.uniform(0, 2 * np.pi, 4000)
    bottom = np.column_stack([r * np.cos(a), r * np.sin(a), np.zeros(4000)])
    po = plan_outlines(np.vstack([shaft, bottom]), cell=0.1)
    assert po.stats.get("vertical") == "vertical, needs profile view"
    assert po.walls == []
