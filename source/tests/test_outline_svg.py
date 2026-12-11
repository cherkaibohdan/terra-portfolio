import sys, xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cavemap.outline import plan_outlines, outlines_svg


def _room():
    rng = np.random.default_rng(0)
    th = rng.uniform(0, 2 * np.pi, 20000); z = rng.uniform(0, 3, 20000)
    walls = np.column_stack([6 * np.cos(th), 4 * np.sin(th), z])
    fx, fy = rng.uniform(-5, 5, 20000), rng.uniform(-3, 3, 20000)
    keep = (fx / 6) ** 2 + (fy / 4) ** 2 < 1
    floor = np.column_stack([fx[keep], fy[keep], np.zeros(keep.sum())])
    ceil = floor.copy(); ceil[:, 2] = 3.0
    return np.vstack([walls, floor, ceil])


def test_svg_is_valid_xml_with_layers(tmp_path):
    po = plan_outlines(_room(), cell=0.1)
    f = tmp_path / "o.svg"
    outlines_svg(f, po, title="A & B <test>")
    root = ET.parse(f).getroot()
    ids = {g.get("id") for g in root.iter("{http://www.w3.org/2000/svg}g")}
    assert {"walls", "extent", "low-ceiling", "open-roof"} <= ids
    assert po.walls, "an enclosed room should produce a wall outline"


def test_sparse_cells_keep_their_ceiling():
    """Two samples per cell (floor 0 m, roof 2 m) must give ~2 m headroom, not 'no roof' (Codex g-022)."""
    xs = np.arange(0, 5, 0.125) + 0.03125
    X, Y = np.meshgrid(xs, xs)
    floor = np.column_stack([X.ravel(), Y.ravel(), np.zeros(X.size)])
    roof = floor.copy(); roof[:, 2] = 2.0
    po = plan_outlines(np.vstack([floor, roof]), cell=0.25)
    assert po.stats["max_headroom_m"] > 1.5
    assert po.stats["open_or_unscanned_roof_m2"] < 1.0
