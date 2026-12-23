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
    # person at 0.12 then 0.5: below tau(person) = 0.15 on frame 0 only
    seq = frames([[("person", 0.12)], [("person", 0.5)], [("person", 0.5)], [("person", 0.5)]])
    a = gm.Run(seq, lambda f: "crossing", gm.MODES["A"], CONFIG, "detailed")
    b = gm.Run(seq, lambda f: "crossing", gm.MODES["B"], CONFIG, "detailed")
    rows = gm.compare(a, b)
    assert [r["status"] for r in rows] == ["matched"]
    assert abs(rows[0]["gain_s"] - 0.2) < 1e-6  # B starts the track one frame earlier


def test_spread_reports_seconds_and_metres():
    s = gm.spread([0.0, 1.0, 2.0])
    assert s["median_s"] == 1.0 and s["median_m"] == 1.4 and s["p90_s"] == 2.0


def _below_then_above(name):
    """A confidence that only the lowered threshold accepts, then one that both
    accept and that is high enough to be spoken."""
    tau = safety_config.class_threshold(CONFIG, name)
    low = safety_config.class_threshold(CONFIG, name, zone="crossing", mode="geo")
    assert low < tau, name
    spoken = CONFIG["safety_loop"]["speech_min_confidence"]
    return round((low + tau) / 2, 4), round(max(tau, spoken) + 0.05, 4)


def test_everywhere_config_lowers_every_zone_dangerous_class_in_every_zone():
    config = gm.everywhere_config(CONFIG)
    union = {k for keys in CONFIG["geo"]["lowered"].values() for k in keys}
    for zone in safety_config.ZONES:
        assert set(config["geo"]["lowered"][zone]) == union
    assert "other" not in CONFIG["geo"]["lowered"]  # the app's own config is untouched


def test_zone_free_baseline_gains_elsewhere_and_places_are_tagged():
    # a person on a crossing (frames 0-3), then a bus on a plain street (frames 6-9);
    # cars, bikes, motorcycles and stairs already sit at the decode floor 0.10, so only
    # first-frame confirmation (C) can change them
    p_low, p_high = _below_then_above("person")
    c_low, c_high = _below_then_above("bus")
    seq = frames([[("person", p_low)], [("person", p_high)], [("person", p_high)], [("person", p_high)], [], [],
                  [("bus", c_low)], [("bus", c_high)], [("bus", c_high)], [("bus", c_high)]])
    zone = lambda f: "crossing" if f.seq < 5 else "other"  # noqa: E731
    place = gm.place_of(CONFIG, zone)
    a = gm.Run(seq, zone, gm.MODES["A"], CONFIG, "detailed")
    b = gm.Run(seq, zone, gm.MODES["B"], CONFIG, "detailed")
    b_all = gm.Run(seq, zone, gm.MODES["B-all"], gm.everywhere_config(CONFIG), "detailed")

    rows_b = {r["class"]: r for r in gm.tag(gm.compare(a, b), seq, place)}
    rows_all = {r["class"]: r for r in gm.tag(gm.compare(a, b_all), seq, place)}
    assert rows_b["person"]["where"] == "zone" and rows_b["bus"]["where"] == "elsewhere"
    # B lowers the threshold only on the crossing; B-all also on the street
    assert abs(rows_b["person"]["gain_s"] - 0.2) < 1e-6 and rows_b["bus"]["gain_s"] == 0
    assert abs(rows_all["person"]["gain_s"] - 0.2) < 1e-6 and abs(rows_all["bus"]["gain_s"] - 0.2) < 1e-6

    objects = [{"class": o["class"], "single": b_all.single_frame(o), "where": place(seq[o["first_alert"]], o["class"])}
               for o in b_all.warned().values()]
    split = gm.summarize(list(rows_all.values()), objects, 0)["by_place"]
    assert split["zone"]["earlier"] == 1 and split["elsewhere"]["earlier"] == 1
    assert "i_a" not in rows_all["bus"] and "i_x" not in rows_all["bus"]
