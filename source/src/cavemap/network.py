"""Branching drafts that retain the observed skeleton's junction connectivity.

A Branch is a polyline between junctions or dead ends. Pure loops get one shared
anchor station. Nearby junctions are never merged by Euclidean proximity: that
can falsely connect parallel passages. Disconnected skeletons are rejected with
an explicit error instead of silently selecting their largest component.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
import numpy as np

from .centerline import (_voxelize, _fill_interior, _skeleton_graph, _prune_spurs, _extend_ends,
                         _smooth_resample, recenter, _gaussian_smooth_path, _segment_in_volume,
                         _constrain_moves, _supported_resample,
                         _points, _positive_number, _positive_integer)
from skimage.morphology import skeletonize


@dataclass
class Branch:
    name: str
    start_key: str            # junction id or "end"
    end_key: str
    xyz: np.ndarray           # (K,3) stations including both end points
    widths: np.ndarray | None = None

    def station_names(self) -> list[str]:
        """Canonical native-export IDs, preserving original per-branch indices."""
        names = []
        for i in range(len(self.xyz)):
            if i == 0 and self.start_key != "end":
                name = f"j{self.start_key}"
            elif i == len(self.xyz) - 1 and self.end_key != "end":
                name = f"j{self.end_key}"
            else:
                name = f"{self.name}_{i}"
            names.append(name.lower())
        return names


@dataclass
class Network:
    branches: list[Branch]
    junctions: dict[str, np.ndarray]     # junction id -> xyz
    graph: nx.Graph
    dropped_m: float = 0.0               # skeleton length removed by explicit spur pruning
    warnings: list[str] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)

    def total_length(self) -> float:
        return float(sum(np.linalg.norm(np.diff(b.xyz, axis=0), axis=1).sum() for b in self.branches))

    def station_list(self) -> list[tuple[str, np.ndarray]]:
        stations = {}
        for branch in self.branches:
            for name, point in zip(branch.station_names(), branch.xyz):
                if name in stations and not np.allclose(stations[name], point, atol=1e-7, rtol=0):
                    raise ValueError(f"shared station {name} has inconsistent coordinates")
                stations[name] = point
        return list(stations.items())


def _key_nodes(g: nx.Graph) -> list[int]:
    return [n for n in g.nodes if g.degree(n) != 2]


def _walk_branches(g: nx.Graph) -> list[tuple[int, int, list[int]]]:
    """Cover every skeleton edge exactly once, retaining all closing loop edges."""
    keys = set(_key_nodes(g))
    # Each pure-cycle component needs its own anchor even when another component
    # has ordinary junctions or dead ends. The extractor rejects disconnection,
    # but the topology decomposition itself must never lose such a component.
    for component in nx.connected_components(g):
        if not keys.intersection(component):
            keys.add(min(component))
    seen_edges = set()
    branches = []
    for key in sorted(keys):
        for neighbor in sorted(g.neighbors(key)):
            edge = frozenset((key, neighbor))
            if edge in seen_edges:
                continue
            path = [key, neighbor]
            seen_edges.add(edge)
            prev, current = key, neighbor
            while current not in keys:
                following = [n for n in g.neighbors(current) if n != prev]
                if len(following) != 1:
                    raise RuntimeError("ambiguous skeleton branch traversal")
                nxt = following[0]
                edge = frozenset((current, nxt))
                if edge in seen_edges:
                    raise RuntimeError("skeleton branch traversal reached an already used edge")
                seen_edges.add(edge)
                path.append(nxt)
                prev, current = current, nxt
            branches.append((path[0], path[-1], path))
    if len(seen_edges) != g.number_of_edges():
        raise RuntimeError("skeleton branch traversal omitted an edge")
    return branches


def extract_network(pts: np.ndarray, voxel: float = 0.5, station_spacing: float = 5.0,
                    min_branch_m: float | None = None, recenter_radius: float = 20.0,
                    *, max_grid_cells: int = 20_000_000,
                    max_skeleton_nodes: int = 250_000) -> Network:
    """Extract a connected draft without proximity joins or hidden omissions.

    Small junction fragments are retained instead of merged. Automatic inferred
    topology and volume reconstruction still require independent survey review.
    ``dropped_m`` records spur pruning; it is not evidence those branches were
    spurious. Requested station spacing is reduced on short loops to preserve
    at least three distinct stations and the closing leg.
    """
    pts = _points(pts)
    voxel = _positive_number(voxel, "voxel")
    station_spacing = _positive_number(station_spacing, "station_spacing")
    recenter_radius = _positive_number(recenter_radius, "recenter_radius")
    max_skeleton_nodes = _positive_integer(max_skeleton_nodes, "max_skeleton_nodes")
    if min_branch_m is not None:
        min_branch_m = _positive_number(min_branch_m, "min_branch_m", zero=True)
    grid, origin = _voxelize(pts, voxel, max_grid_cells=max_grid_cells)
    solid = _fill_interior(grid)
    if solid.sum() == 0:
        raise RuntimeError("interior fill produced nothing")
    skel = skeletonize(solid)
    if np.count_nonzero(skel) > max_skeleton_nodes:
        raise ValueError(f"skeleton exceeds {max_skeleton_nodes} nodes; increase voxel or crop the cloud")
    g = _skeleton_graph(skel, origin, voxel)
    if g.number_of_edges() == 0:
        raise RuntimeError("no usable skeleton branches; check passage closure and voxel size")
    components = nx.number_connected_components(g)
    if components != 1:
        raise RuntimeError(f"skeleton has {components} disconnected components; review and process each explicitly")
    total_before = sum(d["weight"] for _, _, d in g.edges(data=True))
    if min_branch_m is None:
        min_branch_m = max(4 * voxel, 0.5 * np.cbrt(solid.sum()) * voxel * 0.3)
    g = _prune_spurs(g, min_branch_m)
    if g.number_of_edges() == 0:
        raise RuntimeError("spur pruning removed all usable branches; reduce min_branch_m")
    if not nx.is_connected(g):
        raise RuntimeError("spur pruning left disconnected components; review each explicitly")
    total_after = sum(d["weight"] for _, _, d in g.edges(data=True))
    raw = _walk_branches(g)
    # Keep the actual distinct skeleton junctions. Contraction of short paths can
    # erase short loops; geometric proximity can join entirely different paths.
    key_nodes = sorted({n for a, b, _ in raw for n in (a, b) if g.degree(n) != 1})
    jid = {node: str(i) for i, node in enumerate(key_nodes)}
    junctions = {jid[node]: np.array(g.nodes[node]["xyz"], dtype=float, copy=True) for node in key_nodes}
    warnings = ["Skeleton topology is inferred from reconstructed volume; junctions and loops require survey review."]
    dropped_m = max(0.0, float(total_before - total_after))
    if dropped_m > 0:
        warnings.append(f"Spur pruning removed {dropped_m:.3f} m of skeleton; omitted branches require review.")
    branches = []
    diagnostics = {'smoothing_moves_limited_by_volume': 0,
                   'voxel_adjacency': dict(g.graph.get('voxel_adjacency', {})),
                   'observed_surface_contact_segments': 0,
                   'smoothed_segments_outside_volume': 0,
                   'maximum_station_leg_m': 0., 'navigation_validated': False}
    air_support = solid & ~grid
    for bi, (a, b, nodes) in enumerate(raw):
        xyz = np.array([g.nodes[n]["xyz"] for n in nodes], dtype=float)
        original = xyz.copy()
        a_end, b_end = g.degree(a) == 1, g.degree(b) == 1
        is_loop = a == b
        if a_end or b_end:
            ext = _extend_ends(xyz, pts, step=voxel, volume=solid, origin=origin, voxel=voxel)
            if not a_end:
                ext = ext[np.argmin(np.linalg.norm(ext - xyz[0], axis=1)):]
            if not b_end:
                ext = ext[:np.argmin(np.linalg.norm(ext - xyz[-1], axis=1)) + 1]
            xyz = ext
        raw_length = float(np.linalg.norm(np.diff(xyz, axis=0), axis=1).sum())
        spacing = min(station_spacing, raw_length / 3) if is_loop else station_spacing
        # Constrain every stage while junction endpoints remain fixed. Replacing
        # endpoints only after unconstrained smoothing can introduce new chords.
        if not all(_segment_in_volume(x, y, solid, origin, voxel) for x, y in zip(xyz[:-1], xyz[1:])):
            raise RuntimeError(f"branch B{bi} has skeleton legs outside reconstructed volume; review voxel topology")
        if len(xyz) >= 4:
            # Output spacing must not erase the local tangent samples used by
            # recentering; long requested survey legs still need bend evidence.
            coarse_spacing = min(max(voxel, spacing / 2), 4 * voxel)
            if is_loop:
                coarse_spacing = min(coarse_spacing, raw_length / 3)
            candidate = _smooth_resample(xyz, coarse_spacing, 0.05)
            xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
            xyz = _supported_resample(xyz, coarse_spacing, solid, origin, voxel)
        candidate, widths = recenter(xyz, pts, slab=max(0.5, voxel), radius=recenter_radius, return_widths=True,
                                    volume=solid, origin=origin, voxel=voxel)
        width_points = candidate.copy()
        xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
        if len(xyz) >= 4:
            candidate = _gaussian_smooth_path(xyz, sigma_m=widths / 2.0, step=min(1.0, raw_length / 3) if is_loop else 1.0)
            xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
        xyz = _supported_resample(xyz, spacing, solid, origin, voxel)
        if not a_end:
            xyz[0] = junctions[jid[a]]
        if not b_end:
            xyz[-1] = junctions[jid[b]]
        # A smooth curve can cut through a wall even if each correction endpoint
        # was inside. Keep the original graph polyline if any final leg leaves
        # reconstructed support, or if a short closed loop collapses.
        supported = (len(xyz) >= 2 and np.all(np.linalg.norm(np.diff(xyz, axis=0), axis=1) > 1e-9)
                     and (not is_loop or len(np.unique(xyz, axis=0)) >= 3)
                     and all(_segment_in_volume(x, y, solid, origin, voxel) for x, y in zip(xyz[:-1], xyz[1:])))
        if not supported:
            xyz, widths = original, None
            if not all(_segment_in_volume(x, y, solid, origin, voxel) for x, y in zip(xyz[:-1], xyz[1:])):
                raise RuntimeError(f"branch B{bi} has skeleton legs outside reconstructed volume; review voxel topology")
            warnings.append(f"Branch B{bi}: smoothing/extension lacked volume support; retained original skeleton vertices.")
        else:
            # Widths were measured before resampling. Keep them paired with the
            # nearest measured station rather than returning a mismatched array.
            from scipy.spatial import cKDTree
            nearest = cKDTree(width_points).query(xyz)[1]
            widths = widths[nearest]
        branches.append(Branch(name=f"B{bi}", start_key="end" if a_end else jid[a],
                               end_key="end" if b_end else jid[b], xyz=xyz, widths=widths))
        diagnostics['maximum_station_leg_m'] = max(diagnostics['maximum_station_leg_m'],
            float(np.linalg.norm(np.diff(xyz, axis=0), axis=1).max()))
        diagnostics['observed_surface_contact_segments'] += sum(
            not _segment_in_volume(x, y, air_support, origin, voxel) for x, y in zip(xyz[:-1], xyz[1:]))
    # Keep stable raw names: warnings and station identities refer to those names.
    branches.sort(key=lambda branch: -np.linalg.norm(np.diff(branch.xyz, axis=0), axis=1).sum())
    if diagnostics['smoothing_moves_limited_by_volume']:
        warnings.append('Network smoothing retained supported bends; extra stations preserve narrow turns.')
    if diagnostics['observed_surface_contact_segments']:
        warnings.append('Network legs touch observed surface voxels; volume support does not establish free-air clearance.')
    return Network(branches=branches, junctions=junctions, graph=g, dropped_m=dropped_m,
                   warnings=warnings, diagnostics=diagnostics)
