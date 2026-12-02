"""Distance of one detected object from a metric depth map (numpy only).

The 25th percentile of the box trimmed by 10 % per side. Chosen on the
calibration scenes of NYUv2 (3507 objects with Kinect depth over the
object mask, scripts/depth_research.py) and confirmed on its validation
scenes: MAE 0.467 m vs 0.506 (p25, 25 % trim), 0.511 (box median) and
0.522 (previous default with occluder masking); also the best on objects
at the frame border and overlapping objects. On the phone tape frames it
beats the box median by 2x: the median mixes in background seen through
or around the object (chairs, poles, legs). A low percentile leans to the
object's nearest surface - the safe direction for a walking user.

Masking nearer overlapping detections (`mask_occluders`) is off by
default: on real NYUv2 objects it changed 3 % of estimates and was wrong
in 60-66 % of those, pushing them farther away. It still prevents the
synthetic "person in front of a car" case, so it stays available.
"""
import math

import numpy as np

# Fraction trimmed from each side of the box before sampling.
BOX_MARGIN = 0.10
# Percentile of valid depth values inside the trimmed box.
DEPTH_PERCENTILE = 25.0
# See the module docstring.
MASK_OCCLUDERS = False
# Fewer valid pixels than this is too little evidence for a distance.
MIN_VALID_PIXELS = 16
# Masking out overlapping detections may not leave less than this share.
MIN_UNMASKED_SHARE = 0.25
# A neighbour is an occluder only if it is clearly nearer than the object.
OCCLUDER_RATIO = 0.85


def _clamp_box(bbox, width, height):
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    x1 = int(max(0, min(width, math.floor(x1))))
    x2 = int(max(0, min(width, math.ceil(x2))))
    y1 = int(max(0, min(height, math.floor(y1))))
    y2 = int(max(0, min(height, math.ceil(y2))))
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _inner_box(box, margin):
    x1, y1, x2, y2 = box
    mx = int((x2 - x1) * margin)
    my = int((y2 - y1) * margin)
    if x2 - x1 - 2 * mx < 1:
        mx = 0
    if y2 - y1 - 2 * my < 1:
        my = 0
    return x1 + mx, y1 + my, x2 - mx, y2 - my


def object_distance(
    depth_map,
    bbox,
    other_boxes=(),
    percentile=DEPTH_PERCENTILE,
    margin=BOX_MARGIN,
    mask_occluders=None,
):
    """Robust depth of the object in `bbox`, or None without enough evidence.

    `other_boxes` are the other detections of the same frame; they are only
    used with `mask_occluders` (default: MASK_OCCLUDERS). A neighbour
    that overlaps this box and is clearly nearer (a person in front of a
    car) is masked out, so the far object does not take the near one's
    distance. Duplicates and parts of the same object are at a similar
    depth and are kept, because masking them would leave mostly
    background; so is a box covering this one entirely.
    """
    if depth_map is None:
        return None
    depth_map = np.asarray(depth_map)
    if depth_map.ndim != 2 or depth_map.size == 0:
        return None
    height, width = depth_map.shape
    box = _clamp_box(bbox, width, height)
    if box is None:
        return None
    x1, y1, x2, y2 = _inner_box(box, margin)
    region = depth_map[y1:y2, x1:x2]
    valid = np.isfinite(region) & (region > 0)

    if valid.sum() < MIN_VALID_PIXELS:
        return None

    if mask_occluders is None:
        mask_occluders = MASK_OCCLUDERS
    keep = valid.copy()
    for other in other_boxes if mask_occluders else ():
        o = _clamp_box(other, width, height)
        if o is None or o == box:
            continue
        ox1, oy1 = max(o[0], x1) - x1, max(o[1], y1) - y1
        ox2, oy2 = min(o[2], x2) - x1, min(o[3], y2) - y1
        if ox2 <= ox1 or oy2 <= oy1:
            continue
        # Compare the neighbour with the part of this box it does not
        # cover; the covered part would already carry its depth.
        rest = keep.copy()
        rest[oy1:oy2, ox1:ox2] = False
        if rest.sum() < MIN_VALID_PIXELS:
            continue
        own = float(np.percentile(region[rest], percentile))
        nearer = object_distance(depth_map, o, (), percentile, margin, False)
        if nearer is not None and nearer < OCCLUDER_RATIO * own:
            keep = rest
    if keep.sum() >= max(MIN_VALID_PIXELS, MIN_UNMASKED_SHARE * valid.sum()):
        valid = keep

    values = region[valid]
    if values.size < MIN_VALID_PIXELS:
        return None
    distance = float(np.percentile(values, percentile))
    return distance if math.isfinite(distance) and distance > 0 else None
