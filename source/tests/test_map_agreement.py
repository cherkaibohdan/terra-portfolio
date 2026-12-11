"""Map-comparison regressions use analytic geometry, never private cave data."""
import numpy as np
import pytest


def test_complementary_placement_exposes_passage_without_moving_existing_scan():
    from cavemap.map_agreement import aggregate, fit_complementary
    reference = np.zeros((55, 65), dtype=bool)
    reference[5:26, 5:26] = True
    reference[40:44, 42:51] = True
    first = np.ones((21, 21), dtype=bool)
    first_before = first.copy()
    small = [np.array([[0., 0.], [8., 0.], [8., 3.], [0., 3.]])]
    metrics, pose, draft, offset = fit_complementary(reference, small, 1., [(first, (5, 5))], step=90)
    np.testing.assert_array_equal(first, first_before)
    assert metrics['iou'] > .98
    assert pose['mirror'] is False and pose['scale_ratio'] == 1.
    assert pose['registration_status'] == 'unverified-hypothesis'
    assert metrics == aggregate(reference, [(first, (5, 5)), (draft, offset)])[0]


def test_complementary_fit_does_not_invent_unexplained_area():
    from cavemap.map_agreement import fit_complementary
    reference = np.ones((10, 10), dtype=bool)
    polygon = [np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])]
    with pytest.raises(ValueError, match='no unexplained'):
        fit_complementary(reference, polygon, 1., [(reference.copy(), (0, 0))])
    with pytest.raises(ValueError, match='requires existing'):
        fit_complementary(reference, polygon, 1., [])
from PIL import Image, ImageDraw

from cavemap.map_agreement import aggregate, extract_draft_polygons, fit, map_mask, rasterize


def test_full_canvas_union_counts_overlapping_outside_pixels_once():
    reference = np.ones((4, 4), bool)
    draft = np.ones((4, 5), bool)
    result, mr, dr, origin = aggregate(reference, [(draft, (0, -2)), (draft, (0, -2))])
    assert origin == (0, 2)
    assert mr.shape == dr.shape == (4, 6)
    assert result['draft_area_px'] == 20
    assert result['intersection_area_px'] == 12
    assert result['iou'] == pytest.approx(12/24)
    assert result['precision'] == pytest.approx(12/20)
    assert result['recall'] == pytest.approx(12/16)
    assert result['f1'] == pytest.approx(24/36)


def test_disconnected_placements_do_not_invent_bridge():
    reference = np.ones((2, 8), bool)
    draft = np.ones((2, 2), bool)
    result, _, placed, _ = aggregate(reference, [(draft, (0, 0)), (draft, (0, 6))])
    assert not placed[:, 2:6].any()
    assert result['recall'] == pytest.approx(.5)
    assert result['precision'] == 1
    assert result['boundary_mean_px'] > 0


def test_empty_draft_is_missing_coverage_not_perfect_score():
    result, _, _, _ = aggregate(np.ones((5, 5), bool), [])
    assert result['recall'] == result['f1'] == result['iou'] == 0
    assert result['boundary_mean_px'] is None


def test_svg_rings_are_read_in_metres_not_page_coordinates(tmp_path):
    path = tmp_path / 'draft.svg'
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg"><g id="walls" '
                    'transform="translate(900,500) scale(28,-28)">'
                    '<path d="M 0,0 L 10,0 L 10,10 L 0,10 Z"/>'
                    '<path d="M 3,3 L 7,3 L 7,7 L 3,7 Z"/>'
                    '</g><g id="observed-extent"/></svg>')
    polygons = extract_draft_polygons(path)
    assert len(polygons) == 2
    assert np.array_equal(polygons[0].max(0), [10, 10])
    mask = rasterize(polygons, 1, pad=0)
    assert not mask[5, 5]  # Hole survives even-odd fill.
    assert mask[1, 1]
    assert extract_draft_polygons(path, 'observed-extent') == []


@pytest.mark.parametrize('data,attributes', [('M 0,0 L 3,0 L 0,3', ''),
                                           ('M 0,0 Q 3,0 0,3 Z', ''),
                                           ('M 0,0 L 3,0 L 0,3 Z', 'transform="scale(2)"')])
def test_unknown_or_open_svg_geometry_is_rejected(tmp_path, data, attributes):
    path = tmp_path / 'draft.svg'
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg"><g id="walls">'
                    f'<path d="{data}" {attributes}/></g></svg>')
    with pytest.raises(ValueError):
        extract_draft_polygons(path)


def test_fit_keeps_nominal_scale_and_no_reflection_by_default():
    polygon = np.array([[0, 0], [15, 0], [15, 3], [4, 3], [4, 9], [0, 9]])
    original = rasterize([polygon], 2, angle_deg=31.5)
    reference = np.pad(original, ((13, 4), (7, 3)))
    metrics, pose, draft, offset = fit(reference, [polygon], 2, step=6)
    assert pose['mirror'] is False
    assert pose['scale_ratio'] == 1
    assert metrics['iou'] > .96
    check, _, _, _ = aggregate(reference, [(draft, offset)])
    assert check == metrics
    a, b, c, d, e, f = pose['model_to_reference_px']
    transformed = polygon @ np.array([[a, b], [c, d]]) + [e, f]
    image = Image.new('1', (reference.shape[1], reference.shape[0]))
    ImageDraw.Draw(image).polygon([tuple(np.round(p, 9)) for p in transformed], fill=1)
    # Rasterization of affine-transformed model geometry must reproduce the
    # same placed footprint, apart from floating boundary ties at integer pixels.
    _, _, placed, origin = aggregate(reference, [(draft, offset)])
    r, col = origin
    inside = placed[r:r + reference.shape[0], col:col + reference.shape[1]]
    assert np.count_nonzero(np.asarray(image) ^ inside) <= 2


def test_reflection_is_diagnostic_opt_in():
    polygon = np.array([[0, 0], [20, 0], [20, 3], [4, 3], [4, 12], [0, 12]])
    reference = rasterize([polygon], 2, mirror=True)
    ordinary, pose, _, _ = fit(reference, [polygon], 2, step=6)
    diagnostic, diagnostic_pose, _, _ = fit(reference, [polygon], 2, mirrors=(True,), step=6)
    assert not pose['mirror']
    assert diagnostic_pose['mirror']
    assert diagnostic['iou'] > .99
    assert ordinary['iou'] < .8


def test_reference_mask_reports_morphology_and_filled_hole_policy(tmp_path):
    image = Image.new('L', (90, 90), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle([10, 10, 80, 80], outline=0, width=2)
    draw.ellipse([35, 35, 55, 55], outline=0, width=2)
    path = tmp_path / 'reference.png'
    image.save(path)
    mask, diagnostics = map_mask(path, (0, 0, 90, 90), open_px=1, radii=(1, 2, 3))
    assert mask[45, 45]  # The reference scores filled footprint, not obstacles.
    assert diagnostics['interior_holes_filled']
    assert diagnostics['mask_area_px'] == int(mask.sum())
    assert diagnostics['selected_close_radius_px'] in (1, 2, 3)
    assert 0 <= diagnostics['area_spread_fraction_of_max'] < 1


def test_identical_masks_have_zero_symmetric_boundary_distance():
    reference = np.zeros((30, 30), bool)
    reference[3:20, 4:15] = True
    result, _, _, _ = aggregate(reference, [(reference, (0, 0))])
    assert result['iou'] == result['f1'] == 1
    assert result['boundary_mean_px'] == result['boundary_p95_px'] == 0


def test_boundary_distances_use_euclidean_pixels_in_both_directions():
    reference = np.zeros((9, 9), bool)
    reference[1, 1] = True
    draft = np.zeros_like(reference)
    draft[4, 5] = True
    result, _, _, _ = aggregate(reference, [(draft, (0, 0))])
    assert result['boundary_mean_px'] == result['boundary_p95_px'] == 5
    assert result['iou'] == 0


def test_unbounded_canvas_and_invalid_offsets_are_rejected():
    reference = np.ones((5, 5), bool)
    with pytest.raises(ValueError, match='budget'):
        aggregate(reference, [(reference, (10_000, 10_000))])
    with pytest.raises(ValueError, match='integer'):
        aggregate(reference, [(reference, (0.5, 0))])
    with pytest.raises(ValueError, match='budget'):
        rasterize([np.array([[0, 0], [1e10, 0], [0, 1e10]])], 1)
