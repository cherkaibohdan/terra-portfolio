"""Exports: CSV stations, Survex .svx centerline, SVG plan map, PNG figures."""
from __future__ import annotations

import csv
import io
import re

from pathlib import Path

import numpy as np

from .sections import Section


def _points(centerline):
    points = np.asarray(centerline, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 2 or not np.isfinite(points).all():
        raise ValueError("centerline must contain at least two finite xyz stations")
    with np.errstate(over="ignore", invalid="ignore"):
        lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if not np.isfinite(lengths).all():
        raise ValueError("centerline legs exceed finite coordinate range")
    if np.any(lengths < 1e-6):
        raise ValueError("consecutive centerline stations must be distinct")
    return points


def _sections(sections, count):
    by_station = {}
    for section in sections:
        i = section.station
        if not isinstance(i, (int, np.integer)) or isinstance(i, bool) or not 0 <= i < count or i in by_station:
            raise ValueError("sections need distinct valid centerline station indices")
        extents = [section.width, section.height, section.left_wall, section.right_wall,
                   section.floor, section.ceiling]
        if not np.isfinite(extents).all() or section.width < 0 or section.height < 0:
            raise ValueError(f"section {i} has invalid observed dimensions")
        if section.area is not None and (not np.isfinite(section.area) or section.area < 0):
            raise ValueError(f"section {i} has invalid area")
        by_station[i] = section
    return by_station


def _survey_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("survey name must contain only letters, digits, underscores or hyphens")
    return name


def _header(name):
    return ["; GENERATED DRAFT: verify against independent surveyed stations before use.",
            "; Coordinates are nominal metres in the supplied XYZ frame (expected Z-up).",
            "; Geographic orientation, physical scale and measured station ties require verification.",
            "; Station IDs are generated; no identity with measured survey stations is implied.",
            "*begin", "*case tolower", f"*begin {_survey_name(name)}", "*calibrate default",
            "*flags not duplicate not surface not splay", "*cartesian true",
            "*units dx dy dz metres", "*units left right up down metres"]


def _fix(name, point):
    return f"*fix {name} " + " ".join(f"{v:.9f}" for v in point)


def _leg(a, b, delta):
    return f"{a} {b} " + " ".join(f"{v:.9f}" for v in delta)


def stations_csv(path: Path, centerline: np.ndarray, sections: list[Section]) -> None:
    """Write supplied xyz coordinates and observed section metrics in metres."""
    centerline = _points(centerline)
    by_station = _sections(sections, len(centerline))
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["station", "x", "y", "z", "width_m", "height_m", "left_m", "right_m",
                     "floor_m", "ceiling_m", "area_m2", "area_status", "warnings"])
    for i, c in enumerate(centerline):
        row = [i, *(f"{v:.9f}" for v in c)]
        section = by_station.get(i)
        if section is None:
            row += [""] * 7 + ["unavailable", "No supported cross-section at this station."]
        else:
            row += [f"{v:.3f}" for v in (section.width, section.height, -section.left_wall,
                                         section.right_wall, -section.floor, section.ceiling)]
            row += ["" if section.area is None else f"{section.area:.3f}",
                    getattr(section, "area_status", "unavailable"),
                    "; ".join(getattr(section, "warnings", []))]
        writer.writerow(row)
    Path(path).write_text(output.getvalue())


def survex(path: Path, centerline: np.ndarray, sections: list[Section], name: str = "scan") -> None:
    """Export an anchored draft in the supplied frame, with precise cartesian legs.

    LRUD is emitted only for a supported sampled boundary containing the station.
    Omitted rows are explicit comments. These remain estimates requiring review.
    Format: https://survex.com/docs/manual/datafile.htm#data
    """
    centerline = _points(centerline)
    by_station = _sections(sections, len(centerline))
    out = _header(name) + [_fix("0", centerline[0]), "*data cartesian from to dx dy dz"]
    out += [_leg(i, i + 1, b - a) for i, (a, b) in enumerate(zip(centerline[:-1], centerline[1:]))]
    out += ["", "*data passage station left right up down"]
    previous_lrud_station = None
    for i, section in sorted(by_station.items()):
        lrud = [-section.left_wall, section.right_wall, section.ceiling, -section.floor]
        if getattr(section, "area_status", "unavailable") != "estimated" or any(v < 0 for v in lrud):
            out.append(f"; station {i}: LRUD omitted; sampled boundary or station containment is unsupported")
            continue
        if previous_lrud_station is not None and i != previous_lrud_station + 1:
            out.append("*data passage station left right up down")
        out.append(f"{i} " + " ".join(f"{v:.3f}" for v in lrud))
        previous_lrud_station = i
    out += [f"*end {name}", "*end", ""]
    Path(path).write_text("\n".join(out))


def svg_plan(path: Path, centerline: np.ndarray, left: np.ndarray, right: np.ndarray,
             sections: list[Section], scale_px_per_m: float = 10.0, section_every: int = 5) -> None:
    """Plan-view SVG: walls, centerline, stations, and small inset cross-sections. Editable in Inkscape."""
    centerline = _points(centerline)
    _sections(sections, len(centerline))
    if not np.isfinite(scale_px_per_m) or scale_px_per_m <= 0 or section_every < 1:
        raise ValueError("SVG scale and section interval must be positive")
    left, right = np.asarray(left, float).reshape(-1, 2), np.asarray(right, float).reshape(-1, 2)
    if len(left) != len(sections) or len(right) != len(sections) or not np.isfinite(left).all() or not np.isfinite(right).all():
        raise ValueError("wall coordinates must correspond one-to-one with finite section observations")
    allpts = np.vstack([centerline[:, :2], left, right])
    mn = allpts.min(axis=0) - 5
    mx = allpts.max(axis=0) + 5

    def T(p):  # world (x east, y north) -> svg (x right, y down)
        return (p[0] - mn[0]) * scale_px_per_m, (mx[1] - p[1]) * scale_px_per_m

    w, h = (mx - mn) * scale_px_per_m
    poly = lambda arr: " ".join(f"{T(p)[0]:.1f},{T(p)[1]:.1f}" for p in arr)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" viewBox="0 0 {w:.0f} {h:.0f}">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g id="walls" fill="none" stroke="black" stroke-width="1.5">']
    # Gaps in station coverage are unknown wall geometry, not connecting lines.
    splits = np.where(np.diff([s.station for s in sections]) != 1)[0] + 1
    for wall in (left, right):
        for segment in np.split(wall, splits):
            if len(segment) >= 2:
                svg.append(f'<polyline points="{poly(segment)}"/>')
            elif len(segment):
                x, y = T(segment[0])
                svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1"/>')
    svg += ["</g>",
           f'<polyline id="centerline" points="{poly(centerline[:, :2])}" fill="none" stroke="red" stroke-width="0.8" stroke-dasharray="4,3"/>',
           '<g id="stations" fill="red">']
    for i, c in enumerate(centerline):
        x, y = T(c[:2])
        svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.5"/>')
        if i % section_every == 0:
            svg.append(f'<text x="{x+3:.1f}" y="{y-3:.1f}" font-size="8" font-family="sans-serif">{i}</text>')
    svg.append("</g>")
    # inset cross-sections drawn beside their station, same scale
    svg.append('<g id="cross-sections" fill="none" stroke="#333" stroke-width="0.8">')
    for s in sections:
        if s.station % section_every:
            continue
        x0, y0 = T(s.center[:2])
        ox = x0 + (s.right_wall + 3) * scale_px_per_m
        boundary = getattr(s, "boundary2d", None)
        if getattr(s, "area_status", "unavailable") == "estimated" and boundary is not None:
            pts2 = np.asarray(boundary, float)
            d = " ".join(f"{ox + p[0]*scale_px_per_m:.1f},{y0 - p[1]*scale_px_per_m:.1f}" for p in pts2)
            svg.append(f'<polyline points="{d}"/>')
        else:
            # Raw observations keep incomplete boundaries visibly open.
            pts2 = np.asarray(s.local2d, float)
            for p in pts2[::max(1, len(pts2)//200)]:
                svg.append(f'<circle cx="{ox+p[0]*scale_px_per_m:.1f}" cy="{y0-p[1]*scale_px_per_m:.1f}" r="0.6"/>')
        svg.append(f'<text x="{ox:.1f}" y="{y0 + (s.height/2+1)*scale_px_per_m:.1f}" font-size="7" font-family="sans-serif" fill="#333" stroke="none">{s.width:.1f}w x {s.height:.1f}h</text>')
    svg.append("</g>")
    svg.append(f'<text x="10" y="{h-10:.0f}" font-size="10" font-family="sans-serif">scale: {scale_px_per_m:.0f} px/m. Draft generated from point cloud; verify before use.</text>')
    svg.append("</svg>")
    Path(path).write_text("\n".join(svg))


def survex_network(path: Path, net, name: str = "scan") -> None:
    """Export branching drafts with validated junction identities and anchored components."""
    import networkx as nx

    points, legs, graph = {}, [], nx.Graph()
    if not net.branches:
        raise ValueError("network has no branches")
    branch_names = set()
    for branch in net.branches:
        branch_name = _survey_name(branch.name)
        if branch_name.lower() in branch_names:
            raise ValueError("network branch names must be distinct ignoring case")
        branch_names.add(branch_name.lower())
        xyz = _points(branch.xyz)
        names = branch.station_names()
        for station, point in zip(names, xyz):
            _survey_name(station)
            if station in points and not np.allclose(points[station], point, atol=1e-7, rtol=0):
                raise ValueError(f"junction {station} has inconsistent coordinates")
            points[station] = point
            graph.add_node(station)
        for i in range(len(xyz) - 1):
            legs.append(_leg(names[i], names[i + 1], xyz[i + 1] - xyz[i]))
            graph.add_edge(names[i], names[i + 1])
    out = _header(name)
    for component in nx.connected_components(graph):
        station = min(component)
        out.append(_fix(station, points[station]))
    out += ["*data cartesian from to dx dy dz", *legs, f"*end {name}", "*end", ""]
    Path(path).write_text("\n".join(out))
