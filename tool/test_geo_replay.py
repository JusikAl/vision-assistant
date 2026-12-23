"""Tests for geo_replay.py: zones, scoring, parity with a synthetic app log,
and one pass over a tiny generated video with the real model."""
import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geo_replay as replay  # noqa: E402
import safety_config  # noqa: E402

CONFIG = safety_config.load_config()
GEO = CONFIG["geo"]
FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "test" / "fixtures" / "safety_loop_replay.json")
                     .read_text(encoding="utf-8"))
BASE_LAT, BASE_LON = 43.2380, 76.9450
T0 = 1_765_360_000_000  # epoch ms


def feature(zone, *points):
    coords = [[lon, lat] for lat, lon in points]
    geometry = {"type": "Point", "coordinates": coords[0]} if len(coords) == 1 else \
        {"type": "LineString", "coordinates": coords}
    return {"type": "Feature", "zone": zone, "source": "osm", "geometry": geometry}


def test_zone_priority_radius_and_lines():
    road = replay.features_from({"features": [feature("roadway", (BASE_LAT + 0.0002, BASE_LON - 0.001),
                                                      (BASE_LAT + 0.0002, BASE_LON + 0.001))]})
    crossing = replay.features_from({"features": [feature("crossing", (BASE_LAT + 0.0001, BASE_LON))]})
    far_stop = replay.features_from({"features": [feature("stop", (BASE_LAT + 0.001, BASE_LON))]})
    here = (BASE_LAT, BASE_LON)
    zone, distance = replay.classify_zone(here, road, GEO)
    assert zone == "roadway" and 21 < distance < 24  # 0.0002 deg of latitude
    assert replay.classify_zone(here, road + crossing, GEO)[0] == "crossing"  # higher priority
    assert replay.classify_zone(here, far_stop, GEO) == ("other", None)  # 111 m > R = 30 m
    bad = replay.features_from({"features": [{"zone": "park", "geometry": {"type": "Point", "coordinates": [1, 2]}},
                                             {"zone": "stop", "geometry": {"type": "Point", "coordinates": [500, 2]}}]})
    assert bad == []


def test_zone_timeline_falls_back_to_other_like_the_app():
    fixes = [replay.Fix(T0, BASE_LAT, BASE_LON, 5.0), replay.Fix(T0 + 20_000, BASE_LAT, BASE_LON, 80.0)]
    road = replay.features_from({"features": [feature("roadway", (BASE_LAT + 0.0001, BASE_LON - 0.001),
                                                      (BASE_LAT + 0.0001, BASE_LON + 0.001))]})
    timeline = replay.ZoneTimeline(fixes, [(T0 + 1000, road)], GEO)
    assert timeline.at(T0 - 1) == ("other", "noGps")
    assert timeline.at(T0 + 500) == ("other", "noData")
    assert timeline.at(T0 + 2000) == ("roadway", "map")
    assert timeline.at(T0 + 15_000) == ("other", "gpsStale")  # fix older than 10 s
    assert timeline.at(T0 + 20_500) == ("other", "gpsInaccurate")  # 80 m > 50 m
    timeline = replay.ZoneTimeline([replay.Fix(T0 + 40_000, BASE_LAT, BASE_LON, 5.0)], [(T0 + 1000, road)], GEO)
    assert timeline.at(T0 + 40_500) == ("other", "dataStale")  # map data older than 30 s


def test_scoring_counts_missed_false_and_first_warning():
    events = [{"start_s": 1.0, "end_s": 4.0, "class": "car", "note": ""},
              {"start_s": 10.0, "end_s": 12.0, "class": "person", "note": ""}]
    warnings = [{"t_ms": T0 + 2500, "key": "car:right", "classes": ["car"]},
                {"t_ms": T0 + 6000, "key": "tree:left", "classes": ["tree"]},
                {"t_ms": T0 + 11000, "key": "car:left", "classes": ["car"]}]
    result = replay.score(warnings, events, T0, 60.0, lambda t: "roadway" if t < T0 + 5000 else "other")
    overall = result["overall"]
    assert (overall["events"], overall["missed"], overall["false_warnings"]) == (2, 1, 2)
    assert overall["false_per_min"] == 2.0 and overall["first_warning_s_median"] == 1.5
    assert [e["zone"] for e in result["events"]] == ["roadway", "other"]
    minutes = {"roadway": 0.5, "other": 0.5}
    table = replay.by_zone(result, minutes, lambda t: "roadway" if t < T0 + 5000 else "other", T0)
    assert table["roadway"]["missed"] == 0 and table["other"]["missed"] == 1
    assert table["other"]["false_warnings"] == 2 and table["other"]["false_per_min"] == 4.0


# What the session record of the current build carries (GeoExperimentLog).
CURRENT_BUILD = {key: CONFIG["safety_loop"][key] for key in ("same_stairs_gap_ms", "speech_min_confidence")}


def synthetic_log(tmp_path: Path, mode="geo") -> Path:
    """An app log as GeoExperimentLog writes it, with the Dart alerts of the fixture."""
    run = next(r for r in FIXTURE["runs"] if r["mode"] == mode and r["detail"] == "detailed")
    width, height = FIXTURE["image"]
    lines = [{"type": "session", "t": T0, "mono_ms": 0, "mode": mode, "source": "offline", **CURRENT_BUILD},
             {"type": "zones", "t": T0 + 1, "mono_ms": 1, "ok": True, "response": {"features": [
                 feature("roadway", (BASE_LAT + 0.0001, BASE_LON - 0.001), (BASE_LAT + 0.0001, BASE_LON + 0.001))]}}]
    for frame, alerts in zip(FIXTURE["frames"], run["alerts"]):
        mono = frame["t_us"] / 1000
        lines.append({"type": "frame", "t": T0 + mono, "mono_ms": mono, "seq": frame["seq"], "mode": mode,
                      "source": "offline", "zone": frame["zone"], "zone_reason": "map",
                      "lat": BASE_LAT, "lon": BASE_LON, "gps_accuracy_m": 4.0, "gps_age_ms": 300,
                      "image": [width, height], "frame_age_ms": frame["frame_age_ms"],
                      "detections": [{"c": d["class_name"], "p": d["confidence"], "b": d["bbox"]}
                                     for d in frame["detections"]],
                      "alerts": [{"key": a["key"], "priority": a["priority"], "evidence": a["evidence"]}
                                 for a in alerts]})
    path = tmp_path / "geo-test.jsonl"
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n{broken", encoding="utf-8")
    return path


def test_parity_with_an_app_log_is_exact(tmp_path):
    path = synthetic_log(tmp_path)
    records = replay.load_jsonl(path)
    frames = replay.frames_from_log(records)
    zones = replay.ZoneTimeline(replay.gps_from_log(records), replay.zones_from_log(records), GEO)
    report = replay.parity(frames, records, CONFIG, zones, 14.0)
    assert report["mode"] == "geo" and report["frames"] == len(FIXTURE["frames"])
    assert report["alerts_identical_rate"] == 1.0, report["first_mismatches"][:2]
    assert replay.main(["--from-app-log", str(path)]) == 0


def test_log_config_keeps_the_stairs_rule_of_the_build_that_wrote_the_log():
    gap = CONFIG["safety_loop"]["same_stairs_gap_ms"]
    assert gap > 0
    old = replay.log_config([{"type": "session", "mode": "geo"}], CONFIG)
    new = replay.log_config([{"type": "session", "mode": "geo", **CURRENT_BUILD}], CONFIG)
    assert old["safety_loop"]["same_stairs_gap_ms"] == 0 and new == CONFIG
    assert CONFIG["safety_loop"]["same_stairs_gap_ms"] == gap  # not changed in place


def test_cli_scores_both_modes_from_an_app_log(tmp_path, capsys):
    path = synthetic_log(tmp_path)
    events = tmp_path / "events.csv"
    with events.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["start_s", "end_s", "class", "note"])
        writer.writerow([0, 60, "person", "walks in from the left"])
        writer.writerow([5, 30, "Truck", "model spelling is accepted"])
    out = tmp_path / "out"
    assert replay.main(["--app-log", str(path), "--events", str(events), "--out", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    uniform, geo = summary["total"]["uniform"], summary["total"]["geo-threshold"]
    confirm = summary["total"]["geo-confirm"]
    assert uniform["events"] == geo["events"] == confirm["events"] == 2
    assert geo["by_zone"] and "roadway" in geo["by_zone"]
    geo_warnings = (out / "geo-test.geo-threshold.warnings.jsonl").read_text(encoding="utf-8").splitlines()
    uniform_warnings = (out / "geo-test.uniform.warnings.jsonl").read_text(encoding="utf-8").splitlines()
    # The bus is mostly between its uniform (0.25) and roadway (0.15)
    # thresholds: the geo mode warns about it no later than the uniform one.

    def first_bus(lines):
        return min((json.loads(w)["t_s"] for w in lines if "bus" in json.loads(w)["classes"]), default=1e9)

    assert first_bus(geo_warnings) < first_bus(uniform_warnings)
    confirm_warnings = (out / "geo-test.geo-confirm.warnings.jsonl").read_text(encoding="utf-8").splitlines()
    assert first_bus(confirm_warnings) <= first_bus(uniform_warnings)
    assert "by zone" in capsys.readouterr().out


def test_video_runs_through_the_app_model(tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    pytest.importorskip("ai_edge_litert")
    model = Path(__file__).resolve().parents[1] / "assets" / "models" / "yolo11n_rod.tflite"
    if not model.is_file():
        pytest.skip("model not present")
    video = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
    for i in range(20):
        writer.write(np.full((120, 160, 3), 40 + i * 5, dtype=np.uint8))
    writer.release()
    frames = replay.frames_from_video(video, model, fps=4, start_ms=T0, frame_age_ms=200)
    assert 7 <= len(frames) <= 9  # 2 s at 4 fps
    assert frames[0].t_ms == T0 and (frames[0].width, frames[0].height) == (160, 120)
    assert all(abs((b.t_ms - a.t_ms) - 250) <= 100 for a, b in zip(frames, frames[1:]))
