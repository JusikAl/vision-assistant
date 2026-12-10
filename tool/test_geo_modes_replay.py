"""Tests for tool/review/geo_modes_replay.py on synthetic frames."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "review"))

import geo_modes_replay as gm  # noqa: E402
import geo_replay as replay  # noqa: E402
import safety_config  # noqa: E402

CONFIG = safety_config.load_config()


def frames(boxes_per_frame, step_ms=200):
    """One synthetic frame per entry: a list of (class, confidence) boxes, all in the centre."""
    out = []
    for i, boxes in enumerate(boxes_per_frame):
        detections = [{"class_name": c, "confidence": p, "bbox": [280 + 5 * k, 160, 360 + 5 * k, 320]}
                      for k, (c, p) in enumerate(boxes)]
        out.append(replay.Frame(t_ms=1_000_000 + i * step_ms, loop_us=(10_000 + i * step_ms) * 1000,
                                width=640, height=480, frame_age_ms=50.0, detections=detections, seq=i))
    return out


def test_confirm_mode_warns_a_car_one_frame_earlier_and_flags_single_frames():
    # car on frames 0-2; a bus only on frame 4 (a car there would continue the car's track)
    seq = frames([[("car", 0.6)], [("car", 0.6)], [("car", 0.6)], [], [("bus", 0.6)], []])
    a = gm.Run(seq, lambda f: "roadway", gm.MODES["A"], CONFIG, "detailed")
    c = gm.Run(seq, lambda f: "roadway", gm.MODES["C"], CONFIG, "detailed")
    rows = gm.compare(a, c)
    matched = [r for r in rows if r["status"] == "matched"]
    assert len(matched) == 1 and abs(matched[0]["gain_s"] - 0.2) < 1e-6
    new = [r for r in rows if r["status"] == "new"]
    # the bus is never confirmed in A; C warns it and the next frame has no box
    assert len(new) == 1 and new[0]["single_frame_x"] is True
    assert matched[0]["single_frame_x"] is False


def test_threshold_mode_matches_objects_by_shared_detection():
    # person at 0.12 then 0.2: below tau(person) = 0.15 on frame 0 only
    seq = frames([[("person", 0.12)], [("person", 0.2)], [("person", 0.2)], [("person", 0.2)]])
    a = gm.Run(seq, lambda f: "crossing", gm.MODES["A"], CONFIG, "detailed")
    b = gm.Run(seq, lambda f: "crossing", gm.MODES["B"], CONFIG, "detailed")
    rows = gm.compare(a, b)
    assert [r["status"] for r in rows] == ["matched"]
    assert abs(rows[0]["gain_s"] - 0.2) < 1e-6  # B starts the track one frame earlier


def test_spread_reports_seconds_and_metres():
    s = gm.spread([0.0, 1.0, 2.0])
    assert s["median_s"] == 1.0 and s["median_m"] == 1.4 and s["p90_s"] == 2.0
