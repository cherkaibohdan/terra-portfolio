"""Analytic geometry checks; no private scan files required."""
import json

import numpy as np
import pytest
import trimesh

from cavemap.mesh_geometry import (classify_surfaces, load_mesh, mesh_from_arrays,
                                  sample_mesh_surface)


def room():
    box = trimesh.creation.box(extents=[4, 3, 2])
    return mesh_from_arrays(box.vertices, box.faces)


def decks(heights, *, width=4):
    vertices, faces = [], []
    for z in heights:
        i = len(vertices)
        vertices.extend([[0, 0, z], [width, 0, z], [width, 3, z], [0, 3, z]])
        faces.extend([[i, i + 1, i + 2], [i, i + 2, i + 3]])
    return mesh_from_arrays(vertices, faces)


def test_closed_room_geometric_roles_and_connectivity():
    mesh = room()
    roles = classify_surfaces(mesh)
    assert roles.floor.sum() == 2
    assert roles.ceiling.sum() == 2
    assert roles.wall.sum() == 8
    assert not roles.ambiguous.any()
    assert mesh.stats['component_count'] == 1
    assert mesh.stats['boundary_edge_count'] == 0
    assert np.unique(roles.region_ids[roles.floor]).size == 1
    assert np.allclose(roles.lower_z[roles.floor], -1)
    assert np.allclose(roles.upper_z[roles.floor], 1)
    assert np.all(roles.floor.astype(int) + roles.wall + roles.ceiling + roles.ambiguous == 1)


def test_reverse_and_inconsistent_winding_do_not_change_labels():
    mesh = room()
    faces = mesh.faces.copy()
    for selection in [slice(None), slice(None, None, 2)]:
        changed = faces.copy()
        changed[selection] = changed[selection][:, ::-1]
        other = mesh_from_arrays(mesh.vertices, changed)
        for name in ['floor', 'wall', 'ceiling', 'ambiguous']:
            assert np.array_equal(getattr(classify_surfaces(mesh), name),
                                  getattr(classify_surfaces(other), name))


def test_isolated_floor_and_thin_gap_are_unknown():
    one = classify_surfaces(decks([0]))
    assert one.ambiguous.all()
    assert one.stats['single_surface_faces'] == 2
    thin = classify_surfaces(decks([0, 0.1]))
    assert thin.ambiguous.all()


def test_stacked_levels_remain_ambiguous():
    roles = classify_surfaces(decks([0, 1, 3, 4]))
    assert roles.ambiguous.all()
    assert (roles.layer_count == 4).all()
    assert roles.stats['stacked_or_overhang_faces'] == 8


def test_partial_overhang_suppresses_only_overlapping_queries():
    mesh = decks([0, 3])
    cover = decks([1], width=1.5)
    combined = mesh_from_arrays(np.concatenate([mesh.vertices, cover.vertices]),
                                np.concatenate([mesh.faces, cover.faces + len(mesh.vertices)]))
    roles = classify_surfaces(combined)
    # One triangle centroid on either base deck is outside the overhang.
    assert roles.floor.sum() == 1
    assert roles.ceiling.sum() == 1
    assert roles.ambiguous.sum() == 4


def test_wall_requires_actual_connected_vertical_span():
    # Individual triangles are 0.1 high, the shared-edge strip is 0.3 high.
    vertices = np.array([[0, y, z] for z in [0, 0.1, 0.2, 0.3] for y in [0, 1]])
    faces = np.array([[i, i + 1, i + 3] for i in [0, 2, 4]] +
                     [[i, i + 3, i + 2] for i in [0, 2, 4]])
    roles = classify_surfaces(mesh_from_arrays(vertices, faces), min_wall_span=0.25)
    assert roles.wall.all()
    lone = mesh_from_arrays(vertices[:4], faces[[0, 3]])
    assert classify_surfaces(lone, min_wall_span=0.25).ambiguous.all()


def test_scene_instances_transforms_and_gltf_y_up(tmp_path):
    box = trimesh.creation.box(extents=[2, 4, 6])
    scene = trimesh.Scene()
    transform = trimesh.transformations.rotation_matrix(np.pi / 2, [0, 0, 1])
    transform[:3, 3] = [10, 20, 30]
    scene.add_geometry(box, geom_name='geometry', node_name='first', transform=transform)
    second = np.eye(4)
    second[:3, 3] = [-10, 0, 0]
    scene.graph.update(frame_to='second', matrix=second, geometry='geometry')
    path = tmp_path / 'anonymous.glb'
    path.write_bytes(scene.export(file_type='glb'))
    actual = load_mesh(path)
    transformed = np.concatenate([box.vertices @ transform[:3, :3].T + transform[:3, 3],
                                  box.vertices + second[:3, 3]])
    expected = np.column_stack([transformed[:, 0], -transformed[:, 2], transformed[:, 1]])
    assert np.allclose(actual.bounds, [expected.min(0), expected.max(0)])
    assert actual.stats['instance_count'] == 2
    assert actual.stats['component_count'] == 2
    assert actual.stats['face_count'] == 24
    assert actual.stats['y_up_to_z_up'] is True
    unrotated = load_mesh(path, y_up=False)
    assert np.allclose(unrotated.bounds, [transformed.min(0), transformed.max(0)])


def test_preflight_rejects_declared_geometry_before_loading(tmp_path, monkeypatch):
    path = tmp_path / 'large.gltf'
    path.write_text(json.dumps({'asset': {'version': '2.0'},
        'accessors': [{'count': 10000001}, {'count': 30000000}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1}]}]}))
    monkeypatch.setattr(trimesh, 'load', lambda *args, **kw: pytest.fail('must reject before loading'))
    with pytest.raises(ValueError, match='metadata'):
        load_mesh(path)


def test_file_byte_limit_and_instance_count_limit(tmp_path):
    path = tmp_path / 'anonymous.glb'
    path.write_bytes(trimesh.creation.box().export(file_type='glb'))
    with pytest.raises(ValueError, match='byte limit'):
        load_mesh(path, max_file_bytes=10)
    with pytest.raises(ValueError, match='vertex/face limit'):
        load_mesh(path, max_faces=1)


@pytest.mark.parametrize('vertices,faces,message', [
    (np.zeros((0, 3)), [[0, 1, 2]], 'vertices'),
    ([[0, 0, 0], [1, 0, 0], [np.nan, 1, 0]], [[0, 1, 2]], 'finite'),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 3]], 'outside'),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0., 1., 2.]], 'integer'),
    ([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 1]], 'degenerate'),
    ([[0, 0, 0], [1, 0, 0], [2, 0, 0]], [[0, 1, 2]], 'degenerate'),
])
def test_invalid_mesh_rejected(vertices, faces, message):
    with pytest.raises(ValueError, match=message):
        mesh_from_arrays(vertices, faces)


def test_array_limit_and_invalid_parameters():
    mesh = room()
    with pytest.raises(ValueError, match='vertex/face limit'):
        mesh_from_arrays(mesh.vertices, mesh.faces, max_faces=3)
    for kwargs in [dict(horizontal_cos=0.1), dict(min_clearance=0.01),
                   dict(wall_cos=np.nan), dict(bin_size=0), dict(bin_size=1e-100),
                   dict(max_intersection_pairs=0)]:
        with pytest.raises(ValueError):
            classify_surfaces(mesh, **kwargs)


def test_budget_exhaustion_is_reported_and_unknown():
    result = classify_surfaces(room(), max_intersection_pairs=1)
    assert result.stats['unqueried_horizontal_faces'] == 4
    assert not result.floor.any()
    assert not result.ceiling.any()
    assert result.stats['intersection_pairs'] <= 1


def test_area_samples_are_repeatable_and_on_surface():
    mesh = decks([0, 2])
    points, ids = sample_mesh_surface(mesh, 1000)
    repeated, repeat_ids = sample_mesh_surface(mesh, 1000)
    assert np.array_equal(points, repeated)
    assert np.array_equal(ids, repeat_ids)
    assert np.allclose(points[:, 2], mesh.face_centers[ids, 2])
    assert np.all(points >= -1e-12) and np.all(points <= np.array([4, 3, 2]) + 1e-12)
    assert set(ids) == set(range(4))


def test_sloped_passage_and_spatial_bins_do_not_change_roles():
    original = room()
    matrix = trimesh.transformations.rotation_matrix(np.deg2rad(15), [0, 1, 0])[:3, :3]
    mesh = mesh_from_arrays(original.vertices @ matrix.T, original.faces)
    a = classify_surfaces(mesh, bin_size=0.1)
    b = classify_surfaces(mesh, bin_size=5)
    assert a.floor.sum() == 2 and a.ceiling.sum() == 2 and a.wall.sum() == 8
    for name in ['floor', 'wall', 'ceiling', 'ambiguous']:
        assert np.array_equal(getattr(a, name), getattr(b, name))


def test_nonmanifold_connectivity_is_preserved_and_reported():
    vertices = [[0, 0, 0], [0, 1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1]]
    faces = [[0, 1, 2], [0, 1, 3], [0, 1, 4]]
    mesh = mesh_from_arrays(vertices, faces)
    assert mesh.stats['nonmanifold_edge_count'] == 1
    assert mesh.stats['component_count'] == 1
    assert np.array_equal(mesh.faces, faces)
