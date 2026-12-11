"""Voxel graph topology, checked against independent cubical-cell counts."""
import itertools

import networkx as nx
import numpy as np
import pytest
from scipy import ndimage

from cavemap.centerline import _skeleton_graph
from cavemap.network import _walk_branches


def cubical_topology(mask):
    """Betti counts for the union of closed unit cubes, without graph helpers."""
    vertices, edges, faces = set(), set(), set()
    occupied = np.argwhere(mask)
    for p in occupied:
        for bits in itertools.product((0, 1), repeat=3):
            vertices.add(tuple(p + bits))
        for axis in range(3):
            others = [k for k in range(3) if k != axis]
            for bits in itertools.product((0, 1), repeat=2):
                q = p.copy()
                q[others] += bits
                edges.add((axis, *q))
            for side in (0, 1):
                q = p.copy()
                q[axis] += side
                faces.add((axis, *q))
    euler = len(vertices) - len(edges) + len(faces) - len(occupied)
    components = ndimage.label(mask, np.ones((3, 3, 3)))[1]
    cavities = ndimage.label(~np.pad(mask, 1))[1] - 1
    return components, components + cavities - euler


def topology(g):
    components = nx.number_connected_components(g)
    return components, g.number_of_edges() - g.number_of_nodes() + components


def raw_edges(mask):
    coords = np.argwhere(mask)
    return {(i, j) for i, p in enumerate(coords) for j, q in enumerate(coords)
            if j > i and np.max(np.abs(p - q)) <= 1}


def skeleton(paths, shape=(32, 32, 20)):
    mask = np.zeros(shape, dtype=bool)
    for corners in paths:
        for a, b in zip(corners[:-1], corners[1:]):
            a, b = np.asarray(a), np.asarray(b)
            count = int(np.max(np.abs(a - b)))
            points = np.rint(np.linspace(a, b, count + 1)).astype(int)
            mask[tuple(points.T)] = True
    return mask


CASES = [
    ('bend', [[(5, 10, 8), (15, 10, 8), (15, 20, 8)]], 1, 0, 1, 0, 2),
    ('t', [[(5, 15, 8), (25, 15, 8)], [(15, 15, 8), (15, 25, 8)]], 1, 0, 3, 1, 3),
    ('loop', [[(5, 5, 8), (20, 5, 8), (20, 20, 8), (5, 20, 8), (5, 5, 8)]], 1, 1, 1, 0, 0),
    ('one_voxel_hole', [[(10, 10, 8), (12, 10, 8), (12, 12, 8), (10, 12, 8), (10, 10, 8)]], 1, 1, 1, 0, 0),
    ('short_loop_tail', [[(10, 10, 8), (12, 10, 8), (12, 12, 8), (10, 12, 8), (10, 10, 8)],
                         [(5, 10, 8), (10, 10, 8)]], 1, 1, 2, 1, 1),
    ('near_junctions', [[(5, 15, 8), (25, 15, 8)], [(15, 5, 8), (15, 15, 8)],
                        [(16, 15, 8), (16, 25, 8)]], 1, 0, 5, 2, 4),
    ('parallel', [[(5, 15, 8), (25, 15, 8)], [(5, 17, 8), (25, 17, 8)]], 2, 0, 2, 0, 4),
    ('stacked', [[(5, 15, 8), (25, 15, 8)], [(5, 15, 10), (25, 15, 10)]], 2, 0, 2, 0, 4),
    ('detour', [[(5, 10, 8), (10, 10, 8), (10, 25, 8), (12, 25, 8), (12, 10, 8), (20, 10, 8)],
                 [(10, 10, 8), (10, 5, 8)], [(12, 10, 8), (12, 5, 8)]], 1, 0, 5, 2, 4),
    ('two_loops', [[(5, 5, 8), (15, 5, 8), (15, 15, 8), (5, 15, 8), (5, 5, 8)],
                    [(15, 15, 8), (25, 15, 8), (25, 25, 8), (15, 25, 8), (15, 15, 8)]], 1, 2, 2, 1, 0),
]


@pytest.mark.parametrize('name,paths,components,cycles,branches,junctions,leaves', CASES)
def test_voxel_routes_keep_real_loops_and_distinct_passages(name, paths, components, cycles, branches, junctions, leaves):
    mask = skeleton(paths)
    origin, voxel = np.array([10., -20., 35.]), .4
    g = _skeleton_graph(mask, origin, voxel)
    assert topology(g) == cubical_topology(mask) == (components, cycles)
    assert len(_walk_branches(g)) == branches
    assert sum(degree > 2 for _, degree in g.degree()) == junctions
    assert sum(degree == 1 for _, degree in g.degree()) == leaves
    # No geometric contraction, cross-passage link, or moved station is allowed.
    np.testing.assert_array_equal([g.nodes[i]['xyz'] for i in g], origin + (np.argwhere(mask) + .5) * voxel)
    before = raw_edges(mask)
    assert set(g.edges) <= before
    meta = g.graph['voxel_adjacency']
    assert meta['redundant_edges_removed'] == len(before) - len(g.edges)
    assert meta['nodes_moved'] == meta['edges_added'] == 0
    assert meta['local_cells_examined'] <= 4 * len(before)
    assert len(before) <= 13 * len(g)
    raw_removed_length = sum(np.linalg.norm(g.nodes[a]['xyz'] - g.nodes[b]['xyz']) for a, b in before - set(g.edges))
    assert meta['redundant_edge_length_m'] == pytest.approx(raw_removed_length)


@pytest.mark.parametrize('shape', [(2, 2, 2), (3, 3, 1)])
def test_every_small_voxel_configuration_preserves_cubical_topology(shape):
    coords = np.asarray(list(np.ndindex(shape))) + 1
    for bits in range(1, 1 << len(coords)):
        mask = np.zeros(tuple(n + 2 for n in shape), dtype=bool)
        selected = [bool(bits & (1 << i)) for i in range(len(coords))]
        mask[tuple(coords[selected].T)] = True
        graph = _skeleton_graph(mask, np.zeros(3), 1.)
        assert topology(graph) == cubical_topology(mask), (shape, bits)
        assert graph.number_of_nodes() == int(mask.sum())


def test_dense_random_voxels_do_not_erase_real_cycles_or_add_connections():
    rng = np.random.default_rng(68329)
    for _ in range(512):
        mask = np.pad(rng.random((3, 3, 3)) < rng.uniform(.12, .88), 1)
        if not mask.any():
            continue
        expected_components, expected_cycles = cubical_topology(mask)
        graph = _skeleton_graph(mask, np.zeros(3), 1.)
        components, cycles = topology(graph)
        assert components == expected_components
        # A local reduction can leave redundant cycles in dense surface-like
        # inputs. It must never erase a resolved voxel tunnel to simplify them.
        assert cycles >= expected_cycles
        assert set(graph.edges) <= raw_edges(mask)


@pytest.mark.parametrize('case_index', [1, 3, 5])
def test_loop_and_junction_topology_under_all_axis_symmetries(case_index):
    _, paths, components, cycles, branches, junctions, leaves = CASES[case_index]
    original = skeleton(paths)
    for perm in itertools.permutations(range(3)):
        for flips in itertools.product((False, True), repeat=3):
            mask = np.transpose(original, perm)
            for axis, flip in enumerate(flips):
                if flip:
                    mask = np.flip(mask, axis)
            graph = _skeleton_graph(mask, np.zeros(3), 1.)
            assert topology(graph) == (components, cycles)
            assert len(_walk_branches(graph)) == branches
            assert sum(d > 2 for _, d in graph.degree()) == junctions
            assert sum(d == 1 for _, d in graph.degree()) == leaves


def test_reduction_is_deterministic_and_scale_translation_independent():
    mask = np.pad(np.ones((3, 3, 3), dtype=bool), 1)
    first = _skeleton_graph(mask, np.zeros(3), 1.)
    same = _skeleton_graph(mask, np.zeros(3), 1.)
    scaled = _skeleton_graph(mask, np.array([1e6, -500., 200.]), .1)
    assert set(first.edges) == set(same.edges) == set(scaled.edges)
    assert first.graph == same.graph
    assert scaled.graph['voxel_adjacency']['redundant_edge_length_m'] == pytest.approx(
        .1 * first.graph['voxel_adjacency']['redundant_edge_length_m'])


def test_empty_and_single_voxel_graphs_are_preserved():
    mask = np.zeros((3, 3, 3), dtype=bool)
    for occupied in (False, True):
        mask[1, 1, 1] = occupied
        graph = _skeleton_graph(mask, np.zeros(3), 1.)
        assert len(graph) == int(occupied)
        assert not graph.edges
        assert graph.graph['voxel_adjacency']['redundant_edges_removed'] == 0


def test_long_straight_skeleton_needs_only_bounded_local_work():
    mask = np.ones((5_000, 1, 1), dtype=bool)
    graph = _skeleton_graph(mask, np.zeros(3), .4)
    assert topology(graph) == (1, 0)
    assert graph.number_of_edges() == 4_999
    meta = graph.graph['voxel_adjacency']
    assert meta['redundant_edges_removed'] == 0
    assert meta['local_cells_examined'] <= 4 * graph.number_of_edges()
