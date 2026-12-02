"""Model-specific metric calibration.

Depth Anything V2 Metric models already output metres; a correction is
only valid for the model (and camera) it was fitted on.

* Outdoor Small: the original linear fit below (kept for DEPTH_MODEL set
  to the Outdoor model). It does not hold on measured data.
* Every other model (default: Indoor Small): no correction. Measured with
  scripts/depth_research.py on scene-disjoint NYUv2 validation scenes and
  on the phone tape frames, every fitted calibration (linear, polynomial,
  Theil-Sen, Huber, power, piecewise, isotonic) improved the Kinect
  validation scenes only slightly (MAE 0.469 -> 0.424..0.443 m) and made
  the phone camera worse (0.477 -> 0.60..0.80 m): a fit learns the
  calibration camera. Scale-only helped both (0.435 / 0.411 m) but was
  fitted on Kinect and the phone set is one scene, so it is not applied
  until phone measurements from several scenes confirm it.
"""
import math

OUTDOOR_SMALL = "depth-anything/Depth-Anything-V2-Metric-Outdoor-Small-hf"

# Experimental calibration (Outdoor Small) from:
# actual:    1.0, 2.0, 5.0 m
# predicted: 6.0, 9.4, 21.9 m
#
# Audit (scripts/depth_offline_eval.py measured, 150 tape-measured frames
# at 0.5 / 0.75 / 1.0 m, indoor): the fit does not hold there. Calibrated
# distances overestimate by +0.3..+0.9 m, and the raw depth of the
# Outdoor model is not even monotonic (0.75 m reads farther than 1.0 m).
# Three close distances in one scene are not enough to refit, so the
# coefficients are unchanged; distances stay experimental and are never
# marked distance_reliable, so the app does not speak or prioritise them.
# A refit needs measurements at 0.5-5 m in several indoor/outdoor scenes.

CALIBRATION_A = 0.24844
CALIBRATION_B = -0.42231


def calibrate_distance(raw_distance, model_id=OUTDOOR_SMALL):
    if raw_distance is None:
        return None

    raw_distance = float(raw_distance)

    if not math.isfinite(raw_distance) or raw_distance <= 0:
        return None

    if model_id != OUTDOOR_SMALL:
        rounded = round(raw_distance, 2)
        return rounded if rounded > 0 else None

    corrected = (
        CALIBRATION_A * raw_distance
        + CALIBRATION_B
    )

    corrected = round(corrected, 2)

    # Checked after rounding: a raw value just above the intercept would
    # otherwise come back as 0.0 m.
    if corrected <= 0:
        return None

    return corrected
