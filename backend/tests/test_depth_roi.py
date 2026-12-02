"""Object distance from a depth map: synthetic edge cases (numpy only)."""
import math

import numpy as np
import pytest

import depth_roi
from depth_calibration import calibrate_distance

H, W = 120, 160


def scene(background=20.0):
    return np.full((H, W), background, dtype=np.float32)


def test_background_seen_through_object_does_not_inflate_distance():
    # A chair-like object: only 40 % of the box pixels are the object (2 m),
    # the rest is the corridor behind it (12 m).
    depth = scene()
    rng = np.random.default_rng(0)
    box = [40, 20, 120, 100]
    patch = np.where(rng.random((80, 80)) < 0.4, 2.0, 12.0)
    depth[20:100, 40:120] = patch
    assert depth_roi.object_distance(depth, box) == pytest.approx(2.0)
    # The previous estimator (median) returned the background.
    assert depth_roi.object_distance(depth, box, percentile=50) == pytest.approx(12.0)


def test_nearer_neighbour_does_not_lend_its_distance():
    depth = scene()
    car = [20, 20, 140, 100]
    person = [20, 20, 90, 110]  # in front, covers the car's left half
    depth[20:100, 20:140] = 8.0
    depth[20:110, 20:90] = 2.0
    on = {"mask_occluders": True}
    assert depth_roi.object_distance(depth, person, [car], **on) == pytest.approx(2.0)
    assert depth_roi.object_distance(depth, car, [person], **on) == pytest.approx(8.0)
    # Without knowing the neighbour the car would take the person's 2 m.
    assert depth_roi.object_distance(depth, car, **on) == pytest.approx(2.0)


def test_occluder_masking_is_off_by_default():
    # Measured on NYUv2: it was wrong in most cases where it changed the
    # estimate, so by default the box statistic is used as is.
    assert depth_roi.MASK_OCCLUDERS is False
    depth = scene()
    depth[20:100, 20:140] = 8.0
    depth[20:110, 20:90] = 2.0
    assert depth_roi.object_distance(depth, [20, 20, 140, 100], [[20, 20, 90, 110]]) == pytest.approx(2.0)


def test_duplicate_or_same_depth_boxes_are_not_masked():
    depth = scene()
    rng = np.random.default_rng(1)
    depth[20:100, 40:120] = np.where(rng.random((80, 80)) < 0.4, 2.0, 12.0)
    box = [40, 20, 120, 100]
    duplicate = [42, 22, 118, 98]  # second detection of the same object
    part = [60, 40, 100, 80]  # a part of it detected as another class
    assert depth_roi.object_distance(depth, box, [duplicate, part], mask_occluders=True) == pytest.approx(2.0)


def test_containing_box_is_not_masked():
    depth = scene()
    depth[40:80, 60:100] = 1.5  # bag held by a person
    depth[10:110, 40:120][depth[10:110, 40:120] > 2] = 1.8
    bag = [60, 40, 100, 80]
    person = [40, 10, 120, 110]
    assert depth_roi.object_distance(depth, bag, [person], mask_occluders=True) == pytest.approx(1.5)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf, -1.0, 0.0])
def test_invalid_pixels_are_ignored(bad):
    depth = scene(3.0)
    depth[::2, :] = bad
    assert depth_roi.object_distance(depth, [10, 10, 100, 100]) == pytest.approx(3.0)


def test_no_valid_pixels_gives_none():
    depth = np.full((H, W), np.nan, dtype=np.float32)
    assert depth_roi.object_distance(depth, [10, 10, 100, 100]) is None
    assert depth_roi.object_distance(np.zeros((H, W)), [10, 10, 100, 100]) is None


@pytest.mark.parametrize("bbox", [
    None, [], [1, 2, 3], ["a", 0, 1, 1], [np.nan, 0, 10, 10], [0, 0, np.inf, 10],
    [50, 50, 50, 90],  # zero width
    [-100, -100, -10, -10],  # fully outside
    [W + 5, 0, W + 50, 10],
])
def test_malformed_or_empty_boxes_give_none(bbox):
    assert depth_roi.object_distance(scene(), bbox) is None


@pytest.mark.parametrize("depth_map", [None, np.zeros(0), np.ones(10), np.ones((2, 2, 2))])
def test_missing_or_malformed_depth_map_gives_none(depth_map):
    assert depth_roi.object_distance(depth_map, [0, 0, 1, 1]) is None


def test_box_is_clamped_and_reversed_corners_accepted():
    depth = scene(4.0)
    assert depth_roi.object_distance(depth, [-50, -50, W + 50, H + 50]) == pytest.approx(4.0)
    assert depth_roi.object_distance(depth, [100, 100, 10, 10]) == pytest.approx(4.0)


def test_tiny_box_without_enough_evidence_gives_none():
    depth = scene(4.0)
    assert depth_roi.object_distance(depth, [10, 10, 13, 13]) is None  # 9 pixels
    assert depth_roi.object_distance(depth, [10, 10, 15, 15]) == pytest.approx(4.0)


def test_objects_anywhere_in_the_frame():
    depth = scene()
    corners = {(0, 0): 1.0, (0, W - 30): 2.0, (H - 30, 0): 3.0, (H - 30, W - 30): 4.0}
    for (y, x), value in corners.items():
        depth[y:y + 30, x:x + 30] = value
    for (y, x), value in corners.items():
        assert depth_roi.object_distance(depth, [x, y, x + 30, y + 30]) == pytest.approx(value)


def test_result_is_always_finite_and_positive():
    rng = np.random.default_rng(2)
    for _ in range(200):
        depth = rng.normal(5, 4, (H, W)).astype(np.float32)
        depth[rng.random((H, W)) < 0.2] = np.nan
        x1, y1 = rng.integers(-20, W), rng.integers(-20, H)
        box = [x1, y1, x1 + rng.integers(0, 80), y1 + rng.integers(0, 80)]
        value = depth_roi.object_distance(depth, box)
        assert value is None or (math.isfinite(value) and value > 0)


@pytest.mark.parametrize("raw", [None, float("nan"), float("inf"), -1.0, 0.0, 1.0, 1.69, "x"])
def test_calibration_rejects_values_without_a_positive_distance(raw):
    if raw == "x":
        with pytest.raises(ValueError):
            calibrate_distance(raw)
        return
    assert calibrate_distance(raw) is None


def test_calibration_is_monotonic_and_positive():
    assert calibrate_distance(1.71) is None  # rounds to 0.00 m
    raws = np.linspace(1.72, 80, 500)  # 80 m = the Outdoor model's max_depth
    values = [calibrate_distance(r) for r in raws]
    assert all(v is not None and v > 0 for v in values)
    assert all(a <= b for a, b in zip(values, values[1:]))
    assert values[-1] < 20


def test_calibration_is_model_specific():
    from depth_calibration import OUTDOOR_SMALL

    indoor = "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf"
    assert calibrate_distance(1.234, indoor) == 1.23  # metric output, no fit
    assert calibrate_distance(8.0, OUTDOOR_SMALL) == pytest.approx(1.57, abs=0.01)
    assert calibrate_distance(8.0) == calibrate_distance(8.0, OUTDOOR_SMALL)  # old default
    for bad in (None, float("nan"), float("inf"), -1.0, 0.0, 0.004):
        assert calibrate_distance(bad, indoor) is None
