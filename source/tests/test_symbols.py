import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cavemap.outline import plan_outlines
from cavemap.symbols import detect_symbols


def _room_with_block(block=True):
    rng = np.random.default_rng(1)
    n = 60000
    th = rng.uniform(0, 2 * np.pi, n // 3); z = rng.uniform(0, 3, n // 3)
    walls = np.column_stack([6 * np.cos(th), 4 * np.sin(th), z])
    fx, fy = rng.uniform(-6, 6, n), rng.uniform(-4, 4, n)
    keep = (fx / 6) ** 2 + (fy / 4) ** 2 < 0.95
    fx, fy = fx[keep], fy[keep]
    fz = np.zeros_like(fx)
    if block:  # a 1 m x 0.8 m block, 0.5 m tall
        inb = (np.abs(fx - 1) < 0.5) & (np.abs(fy) < 0.4)
        fz[inb] = 0.5
    floor = np.column_stack([fx, fy, fz])
    ceil = np.column_stack([fx, fy, np.full_like(fx, 3.0)])
    return np.vstack([walls, floor, ceil])


def test_block_detected_as_breakdown():
    p = _room_with_block(True)
    po = plan_outlines(p, cell=0.1)
    s = detect_symbols(p, po)
    assert s.stats["breakdown_blocks"] >= 1
    c = np.vstack(s.breakdown).mean(0) + 0  # block centred near x=1, y=0 in original coords
    # origin shift: plan_outlines keeps input coordinates, so compare directly
    assert np.any([np.linalg.norm(b.mean(0) - [1, 0]) < 0.5 for b in s.breakdown])


def test_flat_room_has_no_breakdown():
    p = _room_with_block(False)
    po = plan_outlines(p, cell=0.1)
    s = detect_symbols(p, po)
    assert s.stats["breakdown_blocks"] == 0
