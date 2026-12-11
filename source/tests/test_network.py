"""Topology fixtures independent of synthetic-cave extraction tuning."""
from collections import Counter

import networkx as nx
import numpy as np
import pytest

import cavemap.network as network
from cavemap.network import Branch, Network, _walk_branches, extract_network


def graph(points, edges):
    result = nx.Graph()
    for index, point in enumerate(points):
        result.add_node(index, xyz=np.asarray(point, float))
    for a, b in edges:
        result.add_edge(a, b, weight=float(np.linalg.norm(result.nodes[a]["xyz"] - result.nodes[b]["xyz"])))
    return result


def fix_skeleton(monkeypatch, skeleton_graph):
    """Hold reconstructed skeleton fixed to isolate branch topology decisions."""
    volume = np.ones((40, 40, 40), dtype=bool)
    monkeypatch.setattr(network, "_voxelize", lambda *args, **kwargs: (volume, np.zeros(3)))
    monkeypatch.setattr(network, "_fill_interior", lambda grid: grid)
    monkeypatch.setattr(network, "skeletonize", lambda solid: np.ones((2, 2, 2), dtype=bool))
    monkeypatch.setattr(network, "_skeleton_graph", lambda *args: skeleton_graph.copy())
    monkeypatch.setattr(network, "_extend_ends", lambda xyz, *args, **kwargs: xyz.copy())
    monkeypatch.setattr(network, "recenter", lambda xyz, *args, **kwargs: (xyz.copy(), np.ones(len(xyz))))
    monkeypatch.setattr(network, "_smooth_resample", lambda xyz, *args, **kwargs: xyz.copy())
    monkeypatch.setattr(network, "_gaussian_smooth_path", lambda xyz, *args, **kwargs: xyz.copy())
    monkeypatch.setattr(network, "_supported_resample", lambda xyz, *args, **kwargs: xyz.copy())


def extract_fixed(monkeypatch, skeleton_graph, **kwargs):
    fix_skeleton(monkeypatch, skeleton_graph)
    return extract_network(np.array([[1., 1, 1], [2, 2, 2]]), voxel=1, min_branch_m=0, **kwargs)


def exported_graph(result):
    graph = nx.MultiGraph()
    for branch in result.branches:
        names = branch.station_names()
        graph.add_edges_from(zip(names[:-1], names[1:]))
    return graph


def test_walk_uses_every_edge_once_including_multiple_pure_cycles():
    g = nx.disjoint_union_all([nx.cycle_graph(4), nx.path_graph(3), nx.cycle_graph(5)])
    walked = Counter(frozenset((a, b)) for _, _, path in _walk_branches(g) for a, b in zip(path[:-1], path[1:]))
    assert walked == Counter({frozenset(edge): 1 for edge in g.edges})
    assert sum(start == end for start, end, _ in _walk_branches(g)) == 2


def test_empty_walk_is_empty():
    assert _walk_branches(nx.Graph()) == []


def test_pure_loop_retains_shared_anchor_and_closing_leg(monkeypatch):
    g = graph([[5, 5, 5], [15, 5, 5], [15, 15, 5], [5, 15, 5]], [(0, 1), (1, 2), (2, 3), (3, 0)])
    result = extract_fixed(monkeypatch, g, station_spacing=1000)
    assert len(result.branches) == len(result.junctions) == 1
    branch = result.branches[0]
    assert branch.start_key == branch.end_key == "0"
    assert branch.station_names()[0] == branch.station_names()[-1] == "j0"
    assert len(result.station_list()) == 4
    assert result.total_length() == pytest.approx(40)
    observed = exported_graph(result)
    assert observed.number_of_edges() - observed.number_of_nodes() + 1 == 1
    assert set(dict(observed.degree()).values()) == {2}


def test_nearby_junctions_without_short_connecting_path_stay_distinct(monkeypatch):
    # Two junctions only 1m apart, joined by a real 19m detour around a barrier.
    # Old Euclidean clustering merged both into a fabricated shared station.
    g = graph([[10, 10, 10], [11, 10, 10], [10, 19, 10], [11, 19, 10],
               [5, 10, 10], [10, 5, 10], [16, 10, 10], [11, 5, 10]],
              [(0, 2), (2, 3), (3, 1), (0, 4), (0, 5), (1, 6), (1, 7)])
    result = extract_fixed(monkeypatch, g)
    assert len(result.junctions) == 2
    assert len(result.branches) == 5
    np.testing.assert_allclose(result.junctions["0"], [10, 10, 10])
    np.testing.assert_allclose(result.junctions["1"], [11, 10, 10])
    link = [branch for branch in result.branches if branch.start_key != "end" and branch.end_key != "end"]
    assert len(link) == 1
    assert np.linalg.norm(np.diff(link[0].xyz, axis=0), axis=1).sum() == pytest.approx(19)
    observed = exported_graph(result)
    assert observed.number_of_edges() - observed.number_of_nodes() + 1 == 0


def test_short_loop_at_junction_is_not_swallowed_by_junction_clustering(monkeypatch):
    g = graph([[10, 10, 10], [10.5, 10, 10], [10.25, 10.25, 10], [5, 10, 10]],
              [(0, 1), (1, 2), (2, 0), (0, 3)])
    result = extract_fixed(monkeypatch, g)
    assert len(result.branches) == 2
    loop = [branch for branch in result.branches if branch.start_key == branch.end_key != "end"]
    assert len(loop) == 1
    assert len(np.unique(loop[0].xyz, axis=0)) == 3
    observed = exported_graph(result)
    assert observed.number_of_edges() - observed.number_of_nodes() + 1 == 1


def test_short_connection_between_distinct_junctions_is_retained(monkeypatch):
    g = graph([[10, 10, 10], [10.5, 10, 10], [5, 10, 10], [10, 5, 10], [16, 10, 10], [10.5, 5, 10]],
              [(0, 1), (0, 2), (0, 3), (1, 4), (1, 5)])
    result = extract_fixed(monkeypatch, g)
    assert len(result.junctions) == 2
    assert len(result.branches) == 5
    assert result.dropped_m == 0
    assert result.total_length() == pytest.approx(sum(d["weight"] for _, _, d in g.edges(data=True)))


def test_disconnected_components_fail_explicitly_instead_of_silently_dropping_one(monkeypatch):
    g = graph([[1, 1, 1], [10, 1, 1], [20, 1, 1], [25, 1, 1]], [(0, 1), (2, 3)])
    fix_skeleton(monkeypatch, g)
    with pytest.raises(RuntimeError, match="2 disconnected components"):
        extract_network(np.array([[1., 1, 1], [2, 2, 2]]), min_branch_m=100)


def test_isolated_skeleton_is_rejected_cleanly(monkeypatch):
    fix_skeleton(monkeypatch, graph([[1, 1, 1]], []))
    with pytest.raises(RuntimeError, match="no usable skeleton"):
        extract_network(np.array([[1., 1, 1]]))


@pytest.mark.parametrize("start,end,expected", [
    ("end", "end", ["b7_0", "b7_1", "b7_2"]),
    ("0", "end", ["j0", "b7_1", "b7_2"]),
    ("end", "1", ["b7_0", "b7_1", "j1"]),
    ("0", "1", ["j0", "b7_1", "j1"]),
])
def test_station_ids_preserve_indices_and_match_native_export(start, end, expected):
    branch = Branch("B7", start, end, np.array([[0., 0, 0], [1, 0, 0], [2, 0, 0]]))
    result = Network([branch], {}, nx.Graph())
    assert branch.station_names() == expected
    for (name, point), expected_name, expected_point in zip(result.station_list(), expected, branch.xyz):
        assert name == expected_name
        np.testing.assert_array_equal(point, expected_point)


def test_station_list_rejects_conflicting_shared_junction_coordinates():
    first = Branch("B0", "0", "end", np.array([[0., 0, 0], [1, 0, 0]]))
    second = Branch("B1", "0", "end", np.array([[1., 1, 1], [2, 0, 0]]))
    result = Network([first, second], {}, nx.Graph())
    with pytest.raises(ValueError, match="inconsistent"):
        result.station_list()


def test_smoothing_that_cuts_unsupported_volume_is_constrained(monkeypatch):
    g = graph([[5, 5, 5], [10, 5, 5], [10, 10, 5], [15, 10, 5]], [(0, 1), (1, 2), (2, 3)])
    fix_skeleton(monkeypatch, g)
    monkeypatch.setattr(network, "_smooth_resample", lambda xyz, *args: np.array([xyz[0], [50., 50., 50.], xyz[-1]]))
    result = extract_network(np.array([[1., 1, 1], [2, 2, 2]]), min_branch_m=0)
    points = result.branches[0].xyz
    assert np.all(points >= 0) and np.all(points < 40)
    np.testing.assert_array_equal(points[[0, -1]], [g.nodes[0]['xyz'], g.nodes[3]['xyz']])
    assert result.diagnostics['smoothing_moves_limited_by_volume'] > 0


@pytest.mark.parametrize("kwargs", [{"station_spacing": 0}, {"voxel": np.nan},
    {"recenter_radius": -1}, {"min_branch_m": -1}, {"max_skeleton_nodes": 0}])
def test_invalid_parameters_rejected(kwargs):
    with pytest.raises(ValueError):
        extract_network(np.array([[1., 1, 1], [2, 2, 2]]), **kwargs)


def test_unsupported_original_skeleton_cannot_be_exported_by_fallback(monkeypatch):
    g = graph([[5, 5, 5], [10, 5, 5]], [(0, 1)])
    fix_skeleton(monkeypatch, g)
    monkeypatch.setattr(network, "_segment_in_volume", lambda *args: False)
    with pytest.raises(RuntimeError, match="outside reconstructed volume"):
        extract_network(np.array([[1., 1, 1], [2, 2, 2]]), min_branch_m=0)


def supported_geometry_fixture(monkeypatch, paths):
    """Supply analytic narrow corridors but exercise real branch smoothing.

    Reconstruction and endpoint extension are held fixed, so this checks the
    geometric network stage independently of wall filling and skeletonization.
    """
    from scipy import ndimage
    points, edges, identifiers = [], [], {}
    for corners in paths:
        sampled = []
        for a, b in zip(corners[:-1], corners[1:]):
            a, b = np.array(a), np.array(b)
            n = int(np.max(np.abs(b - a)))
            sampled.extend(np.linspace(a, b, n + 1)[:-1])
        sampled.append(np.asarray(corners[-1]))
        ids = []
        for point in sampled:
            key = tuple(point)
            if key not in identifiers:
                identifiers[key] = len(points)
                points.append(point + .5)
            ids.append(identifiers[key])
        edges.extend(zip(ids[:-1], ids[1:]))
    g = graph(points, edges)
    axis = np.zeros((40, 40, 25), bool)
    axis[tuple(np.floor(points).astype(int).T)] = True
    volume = ndimage.binary_dilation(axis, iterations=1)
    wall = volume & ~ndimage.binary_erosion(volume)
    cloud = np.argwhere(wall).astype(float) + .5
    monkeypatch.setattr(network, '_voxelize', lambda *args, **kwargs: (wall, np.zeros(3)))
    monkeypatch.setattr(network, '_fill_interior', lambda grid: volume.copy())
    monkeypatch.setattr(network, 'skeletonize', lambda solid: axis.copy())
    monkeypatch.setattr(network, '_skeleton_graph', lambda *args: g.copy())
    monkeypatch.setattr(network, '_extend_ends', lambda xyz, *args, **kwargs: xyz.copy())
    return g, volume, cloud


@pytest.mark.parametrize('spacing', [5., 50.])
@pytest.mark.parametrize('paths,cycles,leaves', [
    ([[(8, 6, 8), (8, 26, 8), (22, 26, 8), (22, 6, 8)]], 0, 2),
    ([[(8, 6, 8), (8, 26, 8), (22, 26, 8), (22, 6, 8), (8, 6, 8)]], 1, 0),
    ([[(5, 15, 8), (15, 15, 8), (25, 15, 8)],
      [(15, 15, 8), (15, 28, 8)]], 0, 3),
])
def test_real_smoothing_preserves_narrow_branches_loops_and_hairpins(monkeypatch, spacing, paths, cycles, leaves):
    g, volume, cloud = supported_geometry_fixture(monkeypatch, paths)
    result = extract_network(cloud, voxel=1., station_spacing=spacing, min_branch_m=0.)
    exported = exported_graph(result)
    assert nx.is_connected(exported)
    assert exported.number_of_edges() - exported.number_of_nodes() + 1 == cycles
    assert sum(degree == 1 for _, degree in exported.degree()) == leaves
    # Verify all shared station coordinates and junctions, not only graph shape.
    result.station_list()
    for branch in result.branches:
        if branch.start_key != 'end':
            np.testing.assert_array_equal(branch.xyz[0], result.junctions[branch.start_key])
        if branch.end_key != 'end':
            np.testing.assert_array_equal(branch.xyz[-1], result.junctions[branch.end_key])
        assert branch.widths is not None and len(branch.widths) == len(branch.xyz)
        for a, b in zip(branch.xyz[:-1], branch.xyz[1:]):
            length = np.linalg.norm(b - a)
            assert 0 < length <= spacing + 1e-7
            # Independent dense sampling, deliberately not the support helper.
            sample = np.linspace(a, b, max(2, int(np.ceil(length / .01)) + 1))
            assert volume[tuple(np.floor(sample).astype(int).T)].all()
    # Useful station reduction while retaining the route around the barrier.
    assert exported.number_of_nodes() < g.number_of_nodes()
    raw_length = sum(d['weight'] for _, _, d in g.edges(data=True))
    assert .9 * raw_length <= result.total_length() <= 1.05 * raw_length
    assert not any('retained original skeleton' in warning for warning in result.warnings)
