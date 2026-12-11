"""Analytic topology checks for reconstructed passage volume.

These fixtures distinguish empty passage from an enclosed rock pillar or the
space between separate passages. They do not establish measured field accuracy.
"""
import numpy as np
import pytest
from scipy import ndimage
from scipy.spatial.transform import Rotation

from cavemap.centerline import _fill_interior, _segment_in_volume


@pytest.mark.parametrize('small_wall_gap', [False, True])
def test_ring_passage_keeps_central_rock_pillar(small_wall_gap):
    # A corridor wraps around a rock pillar. In plan, filling the outer outline
    # alone would incorrectly classify that pillar as traversable passage.
    passage = np.zeros((41, 41, 15), dtype=bool)
    passage[5:36, 5:36, 3:12] = True
    passage[13:28, 13:28, :] = False
    wall = passage & ~ndimage.binary_erosion(passage, iterations=3)
    if small_wall_gap:
        # A short sampling hole through the inner wall can be closed by the
        # volume reconstruction. A slice-fill proposal that reopened these
        # inferred wall cells flooded all 2,025 central pillar voxels instead.
        wall[10:13, 20, 7] = False

    reconstructed = _fill_interior(wall)

    # Both sides contain real corridor, but no straight connection may pass
    # through the intervening pillar. Stay away from one-voxel corner rounding.
    assert reconstructed[8, 20, 7]
    assert reconstructed[32, 20, 7]
    assert not reconstructed[14:27, 14:27, 4:11].any()
    assert not _segment_in_volume(
        np.array([8.5, 20.5, 7.5]), np.array([32.5, 20.5, 7.5]),
        reconstructed, np.zeros(3), 1.,
    )


@pytest.mark.parametrize('separation_axis', [1, 2])
def test_parallel_and_stacked_passages_remain_disconnected(separation_axis):
    passage = np.zeros((35, 35, 35), dtype=bool)
    first = [slice(3, 32), slice(5, 14), slice(5, 14)]
    second = list(first)
    second[separation_axis] = slice(20, 29)
    passage[tuple(first)] = True
    passage[tuple(second)] = True
    wall = passage & ~ndimage.binary_erosion(passage)

    reconstructed = _fill_interior(wall)

    # The gap is six voxels wide, comfortably larger than one-voxel closing.
    # This covers both side-by-side and vertically overlapping plan footprints.
    gap = [slice(4, 31), slice(6, 13), slice(6, 13)]
    gap[separation_axis] = slice(14, 20)
    assert not reconstructed[tuple(gap)].any()
    _, components = ndimage.label(reconstructed)
    assert components == 2


def test_nearby_closed_passages_do_not_gain_an_inferred_connection():
    # Two fully observed, individually closed passages are separated by two
    # empty voxel layers. Global closing previously added 406 unsupported gap
    # voxels and merged them. Checks against that incorrect volume could not
    # detect the false connection; independently closing the shells must.
    passage = np.zeros((41, 41, 15), dtype=bool)
    passage[5:16, 5:36, 3:12] = True
    passage[18:29, 5:36, 3:12] = True
    wall = passage & ~ndimage.binary_erosion(passage)

    reconstructed = _fill_interior(wall)

    assert not reconstructed[16:18, 20, 7].any()
    _, components = ndimage.label(reconstructed)
    assert components == 2


@pytest.mark.xfail(
    strict=True,
    reason='Known defect: closing adds a shortcut between arms of one connected passage shell.',
)
def test_connected_hairpin_does_not_gain_a_shortcut_across_rock():
    # Joining the two passages at their far end makes one connected observed
    # shell. Preserving only the number of source components cannot prevent a
    # false shortcut between its arms.
    passage = np.zeros((41, 41, 15), dtype=bool)
    passage[5:16, 5:36, 3:12] = True
    passage[18:29, 5:36, 3:12] = True
    passage[5:29, 29:36, 3:12] = True
    wall = passage & ~ndimage.binary_erosion(passage)
    assert ndimage.label(wall)[1] == 1

    reconstructed = _fill_interior(wall)

    assert not reconstructed[16:18, 20, 7].any()
    assert not _segment_in_volume(
        np.array([10.5, 20.5, 7.5]), np.array([23.5, 20.5, 7.5]),
        reconstructed, np.zeros(3), 1.,
    )


@pytest.mark.parametrize('degrees', [
    pytest.param(degrees, marks=pytest.mark.xfail(
        strict=True,
        reason='Known defect: closing bridges the rock gap in this rotated connected hairpin.',
    )) if degrees != 45 else degrees
    for degrees in (0, 15, 30, 45, 60, 90)
])
def test_rotated_hairpin_keeps_rock_gap_and_real_passage_air(degrees):
    # Sample the same analytic U in differently oriented voxel frames, rather
    # than merely permuting an axis-aligned array. The gap is exactly two model
    # units wide; its staircase discretization changes with orientation.
    i, j, k = np.indices((61, 61, 21))
    angle = np.deg2rad(degrees)
    x = (i - 30)*np.cos(angle) + (j - 30)*np.sin(angle) + 17
    y = -(i - 30)*np.sin(angle) + (j - 30)*np.cos(angle) + 20
    arms = (((5 <= x) & (x < 16)) | ((18 <= x) & (x < 29))) & (5 <= y) & (y < 36)
    join = (5 <= x) & (x < 29) & (29 <= y) & (y < 36)
    passage = (arms | join) & (3 <= k) & (k < 18)
    wall = passage & ~ndimage.binary_erosion(passage)
    rock_gap = (16 <= x) & (x < 18) & (10 <= y) & (y < 25) & (5 <= k) & (k < 16)
    core = ndimage.binary_erosion(passage, iterations=3)
    assert rock_gap.any() and core.any()

    reconstructed = _fill_interior(wall)

    assert not reconstructed[rock_gap].any()
    assert reconstructed[core].all(), 'Rejecting every inferred interior would hide a geometry regression'


def test_small_observed_wall_gap_can_be_repaired_to_recover_the_interior():
    passage = np.zeros((41, 41, 25), dtype=bool)
    passage[5:36, 5:36, 3:22] = True
    wall = passage & ~ndimage.binary_erosion(passage, iterations=3)
    wall[5:8, 20, 12] = False

    # The missing samples make this air region leak until the small wall hole
    # is repaired. A fix which disables all closing would fail this case.
    assert not _fill_interior(wall, close_iter=0)[20, 20, 12]
    reconstructed = _fill_interior(wall)

    assert reconstructed[20, 20, 12]


@pytest.mark.parametrize('opening_axis', [0, 1, 2])
def test_open_passage_end_is_not_fabricated_as_an_enclosed_chamber(opening_axis):
    passage = np.zeros((35, 35, 35), dtype=bool)
    passage[5:30, 5:30, 5:30] = True
    wall = passage & ~ndimage.binary_erosion(passage)
    opening = [slice(None), slice(None), slice(None)]
    opening[opening_axis] = 5
    wall[tuple(opening)] = False

    reconstructed = _fill_interior(wall)

    assert not reconstructed[10:25, 10:25, 10:25].any()


@pytest.mark.parametrize('width', [1, 2])
@pytest.mark.xfail(
    strict=True,
    reason='Known defect: morphological closing erases an observed narrow rock pillar.',
)
def test_thin_full_height_pillar_does_not_disappear_into_passage_support(width):
    passage = np.zeros((41, 41, 25), dtype=bool)
    passage[5:36, 5:36, 3:22] = True
    passage[16:16+width, 16:16+width, :] = False
    wall = passage & ~ndimage.binary_erosion(passage)

    reconstructed = _fill_interior(wall)

    assert reconstructed[10, 16, 12]
    assert not reconstructed[16:16+width, 16:16+width, 5:20].any()


@pytest.mark.xfail(
    strict=True,
    reason='Known defect: repairing a sampling hole can also bridge the rock gap between nearby arms.',
)
def test_repairing_inner_hairpin_wall_does_not_bridge_the_adjacent_rock_gap():
    passage = np.zeros((41, 41, 25), dtype=bool)
    passage[5:16, 5:36, 3:22] = True
    passage[18:29, 5:36, 3:22] = True
    passage[5:29, 29:36, 3:22] = True
    wall = passage & ~ndimage.binary_erosion(passage, iterations=3)
    wall[13:16, 20, 12] = False
    assert not _fill_interior(wall, close_iter=0)[10, 20, 12]

    reconstructed = _fill_interior(wall)

    assert reconstructed[10, 20, 12], 'Useful repair must still recover the actual passage interior'
    assert not reconstructed[16:18, 20, 12].any()
    assert not _segment_in_volume(
        np.array([10.5, 20.5, 12.5]), np.array([23.5, 20.5, 12.5]),
        reconstructed, np.zeros(3), 1.,
    )


@pytest.mark.xfail(
    strict=True,
    reason='Known inference defect: closing can seal narrow rock-column necks and invent an interior room.',
)
def test_bulging_rock_column_does_not_become_an_enclosed_air_pocket():
    # The bulb is rock connected to the exterior through narrow necks above
    # and below. Added closure caps can trap its middle as a false air region.
    passage = np.zeros((41, 41, 25), dtype=bool)
    passage[5:36, 5:36, 3:22] = True
    passage[16:18, 16:18, :] = False
    passage[13:21, 13:21, 8:17] = False
    wall = passage & ~ndimage.binary_erosion(passage)
    assert not _fill_interior(wall, close_iter=0)[16, 16, 12]

    reconstructed = _fill_interior(wall)

    assert reconstructed[10, 16, 12]
    assert not reconstructed[16, 16, 12]


@pytest.mark.xfail(
    strict=True,
    reason='Known inference defect: floodfill treats a nested closed rock interior as another passage region.',
)
def test_enclosed_boulder_in_a_chamber_is_not_an_air_region():
    # Both surfaces are observable from the chamber: its outer walls and the
    # outside of a large boulder. The inside of that boulder is solid rock even
    # though it is a bounded complement component of the observed surfaces.
    chamber = np.zeros((41, 41, 41), dtype=bool)
    chamber[3:38, 3:38, 3:38] = True
    rock = np.zeros_like(chamber)
    rock[13:28, 13:28, 13:28] = True
    wall = ((chamber & ~ndimage.binary_erosion(chamber))
            | (rock & ~ndimage.binary_erosion(rock)))

    reconstructed = _fill_interior(wall)

    assert reconstructed[8, 20, 20]
    assert not reconstructed[14:27, 14:27, 14:27].any()


@pytest.mark.parametrize('angles', [
    pytest.param((0, 0, 0), id='axis-aligned'),
    pytest.param((17, 31, 11), id='inclined'),
    pytest.param((45, 60, 25), id='oblique'),
    pytest.param((90, 0, 0), id='quarter-turn'),
])
def test_nested_room_preserves_actual_air_and_its_connecting_neck(angles):
    # An outer chamber surrounds a rock block. The block contains another
    # room, connected to the outer chamber by a narrow, completely observed
    # neck. A ray can touch the rock's wall tangentially without crossing it:
    # treating every occupied run as a crossing deleted the neck entrance in
    # an experimental two-axis parity filter, despite complete sampling.
    coordinates = np.moveaxis(np.indices((65, 65, 65)), 0, -1) - 32
    rotation = Rotation.from_euler('xyz', angles, degrees=True).as_matrix()
    local = coordinates @ rotation
    x, y, z = (local[..., axis] for axis in range(3))
    chamber = (abs(x) < 22) & (abs(y) < 22) & (abs(z) < 22)
    rock = (abs(x) < 14) & (abs(y) < 14) & (abs(z) < 14)
    inner_room = (abs(x) < 7) & (abs(y) < 7) & (abs(z) < 7)
    neck = (-20 < x) & (x < 0) & (abs(y) < 3) & (abs(z) < 3)
    passage = (chamber & ~rock) | inner_room | neck
    true_air = ndimage.binary_erosion(passage)
    observed_wall = passage & ~true_air
    assert ndimage.label(true_air)[1] == 1

    reconstructed = _fill_interior(observed_wall)

    # Restrict connectivity to independently known air: an incorrect shortcut
    # through filled rock or observed wall voxels must not rescue this check.
    recovered_air = reconstructed & true_air
    assert ndimage.label(recovered_air)[1] == 1, 'Reconstruction severed a real passage connection'
    assert reconstructed[true_air].all(), 'Reconstruction removed known passage air'
    # This test intentionally makes no assertion that baseline-filled rock is
    # valid. The separate pillar/boulder fixtures retain those known failures.
