"""Replays field video (or an app log) through the app's safety loop in both
threshold modes and scores the spoken warnings against labelled events.

Block 4.2 of the SIST2027 plan. Per clip:
  * detections: the app's TFLite model on the video at the app's frame rate,
    with the app's letterbox and decoder (tool/model_quality_gate.py), or the
    detections the app itself logged (--from-app-log, for the parity check);
  * zone per frame: GPS fix (app log or GPX) + the saved map responses (app
    log "zones" records), classified exactly as GeoZoneService does: R, zone
    priority, stale/inaccurate GPS and stale data give "other";
  * safety loop: tool/safety_loop.py, a frame-exact port of SafetyService and
    SmartSceneAnalyzer (checked against Dart by tool/test_safety_loop.py),
    plus the speech queue and cooldowns;
  * the same detections and zones go through "uniform" and "geo" modes; for
    "geo" both strategies of the config flag geo.strategy can be compared in
    one run: geo-threshold (lower tau near danger) and geo-confirm (one-frame
    confirmation of dangerous classes in dangerous zones). Plain "geo" uses
    the strategy written in the config file, as the app does.

Events CSV (seconds from the clip start; class = app class, e.g. person, car):
    start_s,end_s,class,note
    3.2,7.9,car,parked car at the crossing

Metrics per mode: missed events (no spoken warning of the class during the
event), false warnings per minute (spoken warnings outside every event of
their classes), time from event start to the first warning; also by zone.

    # one clip
    python tool/geo_replay.py --video clip1.mp4 --app-log geo-20261210-101500Z.jsonl \\
        --events clip1.csv --video-start 2026-12-10T10:15:03.200Z --out build/replay
    # several clips: a JSON list of {"name", "video", "app_log", "gpx", "events", "video_start"}
    python tool/geo_replay.py --manifest clips.json --out build/replay
    # parity of the Python loop with the phone on one clip
    python tool/geo_replay.py --from-app-log geo-20261210-101500Z.jsonl
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import safety_config  # noqa: E402
from safety_loop import MS, SafetyLoop, SpeechModel, dart_round  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EARTH_RADIUS_M = 6371000.0


# ---------------------------------------------------------------- inputs

def load_jsonl(path: Path) -> list[dict]:
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a log cut off by a crash keeps its complete lines
    return records


def parse_time_ms(value) -> float:
    """Epoch milliseconds from a number or an ISO-8601 time (UTC if no zone)."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp() * 1000


@dataclass
class Fix:
    t_ms: float
    lat: float
    lon: float
    accuracy_m: float


def gps_from_log(records: list[dict]) -> list[Fix]:
    """Fixes as the app saw them: frame time minus the fix age."""
    fixes = {}
    for r in records:
        if r.get("type") != "frame" or r.get("lat") is None or r.get("lon") is None:
            continue
        at = r["t"] - (r.get("gps_age_ms") or 0)
        fixes[round(at)] = Fix(at, r["lat"], r["lon"], r.get("gps_accuracy_m") or math.inf)
    return sorted(fixes.values(), key=lambda f: f.t_ms)


def gps_from_gpx(path: Path, accuracy_m: float) -> list[Fix]:
    fixes = []
    for point in ET.parse(path).getroot().iter():
        if not point.tag.endswith("trkpt"):
            continue
        when = next((c.text for c in point if c.tag.endswith("time")), None)
        if when is None:
            continue
        hdop = next((c.text for c in point if c.tag.endswith("hdop")), None)
        accuracy = float(hdop) * 5 if hdop else accuracy_m
        fixes.append(Fix(parse_time_ms(when), float(point.get("lat")), float(point.get("lon")), accuracy))
    return sorted(fixes, key=lambda f: f.t_ms)


@dataclass
class ZoneFeature:
    zone: str
    points: list  # [(lat, lon)]


def features_from(response: dict) -> list[ZoneFeature]:
    """ZoneFeature.fromJson for every feature of a saved response."""
    result = []
    for raw in (response.get("features") or [])[:2000]:
        if not isinstance(raw, dict) or raw.get("zone") not in ("crossing", "roadway", "stop", "entrance"):
            continue
        geometry = raw.get("geometry") or {}
        coords = geometry.get("coordinates")
        if geometry.get("type") == "Point":
            pairs = [coords]
        elif geometry.get("type") == "LineString" and isinstance(coords, list):
            pairs = coords[:500]
        else:
            continue
        points = [(float(p[1]), float(p[0])) for p in pairs
                  if isinstance(p, list) and len(p) >= 2 and all(isinstance(v, (int, float)) for v in p[:2])
                  and abs(p[1]) <= 90 and abs(p[0]) <= 180]
        if points:
            result.append(ZoneFeature(raw["zone"], points))
    return result


def zones_from_log(records: list[dict]) -> list[tuple[float, list[ZoneFeature]]]:
    """(time, features) of every successful map response, oldest first."""
    return [(r["t"], features_from(r.get("response") or {}))
            for r in records if r.get("type") == "zones" and r.get("ok")]


# ---------------------------------------------------------------- zones (GeoZoneService)

def _rad(deg):
    return deg * math.pi / 180


def distance_m(a, b) -> float:
    d_lat, d_lon = _rad(b[0] - a[0]), _rad(b[1] - a[1])
    h = math.sin(d_lat / 2) ** 2 + math.cos(_rad(a[0])) * math.cos(_rad(b[0])) * math.sin(d_lon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1, math.sqrt(h)))


def distance_to_polyline(p, line) -> float:
    if not line:
        return math.inf
    if len(line) == 1:
        return distance_m(p, line[0])
    k = math.cos(_rad(p[0]))

    def xy(q):
        return _rad(q[1] - p[1]) * k * EARTH_RADIUS_M, _rad(q[0] - p[0]) * EARTH_RADIUS_M

    best = math.inf
    for a, b in zip(line, line[1:]):
        (ax, ay), (bx, by) = xy(a), xy(b)
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else min(1.0, max(0.0, -(ax * dx + ay * dy) / length2))
        cx, cy = ax + t * dx, ay + t * dy
        best = min(best, math.sqrt(cx * cx + cy * cy))
    return best


def classify_zone(position, features: list[ZoneFeature], geo: dict) -> tuple[str, float | None]:
    nearest = {}
    for feature in features:
        d = distance_to_polyline(position, feature.points)
        if d <= geo["radius_m"] and d < nearest.get(feature.zone, math.inf):
            nearest[feature.zone] = d
    for zone in geo["zone_priority"]:
        if zone in nearest:
            return zone, nearest[zone]
    return "other", None


class ZoneTimeline:
    def __init__(self, fixes: list[Fix], responses: list[tuple[float, list[ZoneFeature]]], geo: dict):
        self.fixes, self.responses, self.geo = fixes, sorted(responses, key=lambda r: r[0]), geo

    def at(self, t_ms: float) -> tuple[str, str]:
        """(zone, reason) at wall time t, as GeoZoneService.estimate()."""
        fix = next((f for f in reversed(self.fixes) if f.t_ms <= t_ms), None)
        if fix is None:
            return "other", "noGps"
        if t_ms - fix.t_ms > self.geo["max_fix_age_s"] * 1000:
            return "other", "gpsStale"
        if not math.isfinite(fix.accuracy_m) or fix.accuracy_m > self.geo["max_gps_accuracy_m"]:
            return "other", "gpsInaccurate"
        data = next((r for r in reversed(self.responses) if r[0] <= t_ms), None)
        if data is None:
            return "other", "noData"
        if t_ms - data[0] > self.geo["max_data_age_s"] * 1000:
            return "other", "dataStale"
        return classify_zone((fix.lat, fix.lon), data[1], self.geo)[0], "map"


# ---------------------------------------------------------------- detections

@dataclass
class Frame:
    t_ms: float          # wall time (GPS, zones)
    loop_us: int         # safety loop clock
    width: int
    height: int
    frame_age_ms: float
    detections: list
    seq: int
    logged: dict | None = None  # the app's own frame record (parity)


def frames_from_log(records: list[dict]) -> list[Frame]:
    frames = []
    for r in records:
        if r.get("type") != "frame":
            continue
        width, height = r.get("image") or (0, 0)
        mono = r.get("mono_ms")
        frames.append(Frame(
            t_ms=r["t"], loop_us=dart_round((mono if mono is not None else r["t"]) * 1000),
            width=width, height=height, frame_age_ms=r.get("frame_age_ms") or 0.0,
            detections=[{"class_name": d["c"], "confidence": d["p"], "bbox": d["b"]} for d in r.get("detections", [])],
            seq=r.get("seq", len(frames)), logged=r))
    return frames


def frames_from_video(video: Path, model: Path, fps: float, start_ms: float, frame_age_ms: float,
                      rotate: int = 0, threads: int = 4, pipeline: str | None = None) -> list[Frame]:
    """The app's model and decoder on frames sampled at ``fps``. Pipeline
    "dart" (default when build/yolo_bridge.exe exists) preprocesses like the
    phone, from NV21; "python" uses the letterbox() mirror."""
    import cv2
    import numpy as np
    from PIL import Image

    import model_quality_gate as gate

    if pipeline is None:
        pipeline = "dart" if gate.DART_BRIDGE.is_file() else "python"
        if pipeline == "python":
            print(f"warning: {gate.DART_BRIDGE} missing, using the letterbox() mirror", file=sys.stderr)
    dart = gate.DartPreprocessor() if pipeline == "dart" else None
    try:
        return _video_frames(video, model, fps, start_ms, frame_age_ms, rotate, threads, dart)
    finally:
        if dart is not None:
            dart.close()


def _video_frames(video, model, fps, start_ms, frame_age_ms, rotate, threads, dart) -> list[Frame]:
    import cv2
    import numpy as np
    from PIL import Image

    import model_quality_gate as gate

    interpreter = gate.interpreter_for(model, threads)
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    channels_first = list(input_detail["shape"])[1] == 3
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise SystemExit(f"cannot open {video}")
    frames, next_ms, seq = [], 0.0, 0
    rotations = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
    while True:
        ok, bgr = capture.read()
        if not ok:
            break
        position = capture.get(cv2.CAP_PROP_POS_MSEC)
        if position + 1e-6 < next_ms:
            continue
        next_ms = position + 1000 / fps
        if rotate:
            bgr = cv2.rotate(bgr, rotations[rotate])
        image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        width, height = image.size
        if dart is not None:
            tensor, scale, pad_left, pad_top = dart(image, nhwc=not channels_first)
        else:
            tensor, scale, pad_left, pad_top = gate.letterbox(image)
            if channels_first:
                tensor = tensor.transpose(2, 0, 1)
        interpreter.set_tensor(input_detail["index"], tensor[None].astype(np.float32))
        interpreter.invoke()
        decoded = gate.decode(interpreter.get_tensor(output_detail["index"]), scale, pad_left, pad_top, width, height)
        detections = [{"class_name": gate.CLASS_NAMES[cls], "confidence": score, "bbox": box}
                      for score, cls, box in decoded]
        t = start_ms + position
        frames.append(Frame(t, dart_round(t * 1000), width, height, frame_age_ms, detections, seq))
        seq += 1
    capture.release()
    return frames


# ---------------------------------------------------------------- replay and scoring

REPLAY_MODES = ("uniform", "geo", "geo-threshold", "geo-confirm")


def mode_config(mode: str, config: dict) -> tuple[str, dict]:
    """Replay mode -> (safety loop mode, config with geo.strategy set)."""
    if mode not in REPLAY_MODES:
        raise ValueError(f"mode must be one of {REPLAY_MODES}")
    if mode.startswith("geo-"):
        return "geo", safety_config.with_strategy(config, mode[len("geo-"):])
    return mode, config


def replay(frames: list[Frame], zone_of, mode: str, config: dict, speech_cps: float,
           detail: str = "detailed", track_offset: int = 0) -> dict:
    mode, config = mode_config(mode, config)
    loop, speech = SafetyLoop(config, detail=detail), SpeechModel(config, chars_per_second=speech_cps)
    # The app numbers tracks from its start, not from the log's: a log that
    # began while the service was running starts at a higher id.
    loop.next_track_id = track_offset
    per_frame = []
    for frame in frames:
        zone = zone_of(frame)
        alerts = loop.evaluate(frame.detections, frame.width, frame.height, frame.loop_us, frame.frame_age_ms,
                               zone=zone, mode=mode, frame_seq=frame.seq)
        speech.on_frame(alerts, frame.loop_us)
        per_frame.append({"seq": frame.seq, "t_ms": frame.t_ms, "zone": zone,
                          "alerts": [{"key": a.key, "priority": a.priority} for a in alerts],
                          "evidence_tracks": [[e["track"] for e in a.evidence] for a in alerts],
                          # Track id -> camera time (loop clock, us) of its first frame.
                          "tracks": {t.id: t.first_camera_at for t in loop.tracks},
                          # Tracks with a box above their threshold in this frame: id -> [class, x1, y1, x2, y2].
                          "seen": {t.id: [t.name, t.box.x1, t.box.y1, t.box.x2, t.box.y2]
                                   for t in loop.tracks if t.last_seen == frame.loop_us}})
    if frames:
        speech.advance(frames[-1].loop_us + 10_000 * MS)
    # Speech times back on the wall clock of the clip.
    offset_ms = (frames[0].t_ms - frames[0].loop_us / 1000) if frames else 0.0
    warnings = [{**s, "t_ms": s["t_us"] / 1000 + offset_ms} for s in speech.spoken]
    return {"frames": per_frame, "warnings": warnings}


def read_events(path: Path) -> list[dict]:
    events = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if not row.get("class"):
                continue
            events.append({"start_s": float(row["start_s"]), "end_s": float(row["end_s"]),
                           "class": safety_config.app_key(row["class"]), "note": row.get("note", "")})
    return events


def score(warnings: list[dict], events: list[dict], start_ms: float, duration_s: float,
          zone_at, late_s: float = 0.0) -> dict:
    """Missed events, false warnings per minute and time to first warning."""
    def rel(w):
        return (w["t_ms"] - start_ms) / 1000

    def covers(event, w):
        return event["start_s"] <= rel(w) <= event["end_s"] + late_s and event["class"] in w["classes"]

    per_event = []
    for event in events:
        hits = [rel(w) for w in warnings if covers(event, w)]
        per_event.append({**event, "zone": zone_at(start_ms + event["start_s"] * 1000),
                          "warned": bool(hits), "first_s": (min(hits) - event["start_s"]) if hits else None})
    false = [w for w in warnings if not any(covers(e, w) for e in events)]
    latencies = [e["first_s"] for e in per_event if e["first_s"] is not None]
    minutes = duration_s / 60

    def summary(selected_events, selected_false, minutes_in):
        missed = sum(not e["warned"] for e in selected_events)
        return {"events": len(selected_events), "missed": missed,
                "miss_rate": round(missed / len(selected_events), 4) if selected_events else None,
                "false_warnings": len(selected_false), "minutes": round(minutes_in, 3),
                "false_per_min": round(len(selected_false) / minutes_in, 3) if minutes_in else None}

    return {"overall": {**summary(per_event, false, minutes),
                        "warnings": len(warnings),
                        "first_warning_s_median": round(statistics.median(latencies), 3) if latencies else None,
                        "first_warning_s_mean": round(statistics.fmean(latencies), 3) if latencies else None},
            "events": per_event,
            "false": [{"t_s": round(rel(w), 3), "key": w["key"], "classes": w["classes"]} for w in false]}


def zone_minutes(frames: list[Frame], zone_of) -> dict[str, float]:
    minutes = {}
    for a, b in zip(frames, frames[1:]):
        gap = min(b.t_ms - a.t_ms, 2000)  # a long pause does not count as time in a zone
        zone = zone_of(a)
        minutes[zone] = minutes.get(zone, 0.0) + gap / 60000
    return minutes


def by_zone(result: dict, minutes: dict[str, float], zone_at, start_ms: float) -> dict:
    table = {}
    for zone in safety_config.ZONES:
        events = [e for e in result["events"] if e["zone"] == zone]
        false = [f for f in result["false"] if zone_at(start_ms + f["t_s"] * 1000) == zone]
        missed = sum(not e["warned"] for e in events)
        m = minutes.get(zone, 0.0)
        if events or false or m:
            table[zone] = {"events": len(events), "missed": missed,
                           "miss_rate": round(missed / len(events), 4) if events else None,
                           "false_warnings": len(false), "minutes": round(m, 3),
                           "false_per_min": round(len(false) / m, 3) if m else None}
    return table


# ---------------------------------------------------------------- parity with the app log

def track_offset(frames: list[Frame], result: dict) -> int:
    """App track id minus replay track id on the first alert both have."""
    for frame, replayed in zip(frames, result["frames"]):
        app = [[e.get("track") for e in a.get("evidence") or []] for a in (frame.logged or {}).get("alerts", [])]
        for mine, theirs in zip(replayed["evidence_tracks"], app):
            if mine and theirs and theirs[0] is not None:
                return theirs[0] - mine[0]
    return 0


def log_config(records: list[dict], config: dict) -> dict:
    """The config with the stairs cooldown rule of the build that wrote the
    log: its session record, or 0 (one cooldown per track) when the record has
    no same_stairs_gap_ms (builds up to 0.1.0-beta.4)."""
    session = next((r for r in records if r.get("type") == "session"), {})
    return {**config, "safety_loop": {**config["safety_loop"],
                                      "speech_min_confidence": session.get("speech_min_confidence", 0),
                                      "same_stairs_gap_ms": session.get("same_stairs_gap_ms", 0)}}


def log_detail(records: list[dict]) -> str:
    """Warning detail of an app log: the session record (logged since
    2026-12-10), else inferred from brief-mode keys (vehicle:..., obstacle:...)."""
    session = next((r for r in records if r.get("type") == "session"), {})
    if session.get("detail") in ("detailed", "brief"):
        return session["detail"]
    keys = [a.get("key", "") for r in records if r.get("type") == "frame" for a in r.get("alerts") or []]
    return "brief" if any(k.split(":")[0] in ("vehicle", "obstacle") for k in keys) else "detailed"


def parity(frames: list[Frame], records: list[dict], config: dict, zones: ZoneTimeline, speech_cps: float) -> dict:
    """Replays the app's own detections with the app's own zone per frame and
    compares the alerts frame by frame, the zone estimate, and the speech."""
    mode = next((r.get("mode") for r in records if r.get("type") == "session"), None) or "uniform"
    detail = log_detail(records)
    config = log_config(records, config)
    logged_zone = {f.seq: (f.logged or {}).get("zone", "other") for f in frames}
    result = replay(frames, lambda f: logged_zone[f.seq], mode, config, speech_cps, detail)
    offset = track_offset(frames, result)
    if offset:
        result = replay(frames, lambda f: logged_zone[f.seq], mode, config, speech_cps, detail, offset)
    same_alerts = same_zone = 0
    mismatches = []
    for frame, replayed in zip(frames, result["frames"]):
        app = [{"key": a["key"], "priority": a["priority"]} for a in (frame.logged or {}).get("alerts", [])]
        if app == replayed["alerts"]:
            same_alerts += 1
        elif len(mismatches) < 20:
            mismatches.append({"seq": frame.seq, "app": app, "replay": replayed["alerts"]})
        if zones.at(frame.t_ms)[0] == logged_zone[frame.seq]:
            same_zone += 1
    app_speech = [r for r in records if r.get("type") == "speech"]
    matched, used = 0, set()
    for spoken in app_speech:
        for i, w in enumerate(result["warnings"]):
            if i not in used and w["key"] == spoken["key"] and abs(w["t_ms"] - spoken["t"]) <= 1500:
                used.add(i)
                matched += 1
                break
    n = len(frames)
    return {"mode": mode, "detail": detail, "track_offset": offset, "frames": n,
            "alerts_identical": same_alerts, "alerts_identical_rate": round(same_alerts / n, 4) if n else None,
            "zone_agreement_rate": round(same_zone / n, 4) if n else None,
            "speech_app": len(app_speech), "speech_replay": len(result["warnings"]), "speech_matched": matched,
            "first_mismatches": mismatches}


# ---------------------------------------------------------------- CLI

def run_clip(clip: dict, args, config: dict) -> dict:
    records = load_jsonl(Path(clip["app_log"])) if clip.get("app_log") else []
    fixes = gps_from_gpx(Path(clip["gpx"]), args.gpx_accuracy) if clip.get("gpx") else gps_from_log(records)
    zones = ZoneTimeline(fixes, zones_from_log(records) + [
        (parse_time_ms(r["t"]), features_from(r.get("response") or r))
        for r in (load_jsonl(Path(clip["zones"])) if clip.get("zones") else [])], config["geo"])
    log_frames = frames_from_log(records)
    if clip.get("video"):
        if clip.get("video_start") is None:
            raise SystemExit(f"{clip['name']}: video_start (UTC time of the first video frame) is required")
        intervals = [b.t_ms - a.t_ms for a, b in zip(log_frames, log_frames[1:]) if 0 < b.t_ms - a.t_ms < 2000]
        fps = args.fps or (1000 / statistics.median(intervals) if intervals else 4.0)
        age = args.frame_age_ms if args.frame_age_ms is not None else (
            statistics.median(f.frame_age_ms for f in log_frames) if log_frames else 200.0)
        frames = frames_from_video(Path(clip["video"]), args.model, fps, parse_time_ms(clip["video_start"]), age,
                                   clip.get("rotate", args.rotate), args.threads, args.pipeline)
        source = {"detections": "video", "fps": round(fps, 3), "frame_age_ms": age,
                  "pipeline": args.pipeline or "auto"}
    else:
        frames = log_frames
        source = {"detections": "app log"}
    if not frames:
        raise SystemExit(f"{clip['name']}: no frames")
    zone_cache = {}

    def zone_at(t_ms):
        key = round(t_ms)
        if key not in zone_cache:
            zone_cache[key] = zones.at(t_ms)[0]
        return zone_cache[key]

    def zone_of(frame):
        return zone_at(frame.t_ms)

    start_ms = parse_time_ms(clip["video_start"]) if clip.get("video_start") is not None else frames[0].t_ms
    duration_s = (frames[-1].t_ms - frames[0].t_ms) / 1000
    events = read_events(Path(clip["events"])) if clip.get("events") else []
    minutes = zone_minutes(frames, zone_of)
    out = {"clip": clip["name"], **source, "frames": len(frames), "duration_s": round(duration_s, 2),
           "zone_minutes": {k: round(v, 3) for k, v in minutes.items()}, "modes": {}}
    for mode in args.modes:
        result = replay(frames, zone_of, mode, config, args.speech_cps)
        scored = score(result["warnings"], events, start_ms, duration_s, zone_at, args.late_s)
        out["modes"][mode] = {**scored, "by_zone": by_zone(scored, minutes, zone_at, start_ms)}
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            with (args.out / f"{clip['name']}.{mode}.warnings.jsonl").open("w", encoding="utf-8") as stream:
                for w in result["warnings"]:
                    stream.write(json.dumps({"t_s": round((w["t_ms"] - start_ms) / 1000, 3), **{
                        k: w[k] for k in ("key", "text", "priority", "classes", "frame_seq", "evidence")}},
                        ensure_ascii=False) + "\n")
    return out


def aggregate(clips: list[dict], modes: list[str]) -> dict:
    total = {}
    for mode in modes:
        events = [e for c in clips for e in c["modes"][mode]["events"]]
        false = sum(c["modes"][mode]["overall"]["false_warnings"] for c in clips)
        minutes = sum(c["duration_s"] for c in clips) / 60
        missed = sum(not e["warned"] for e in events)
        latencies = [e["first_s"] for e in events if e["first_s"] is not None]
        zones = {}
        for zone in safety_config.ZONES:
            rows = [c["modes"][mode]["by_zone"][zone] for c in clips if zone in c["modes"][mode]["by_zone"]]
            if rows:
                ev = sum(r["events"] for r in rows)
                ms = sum(r["missed"] for r in rows)
                fw = sum(r["false_warnings"] for r in rows)
                mi = sum(r["minutes"] for r in rows)
                zones[zone] = {"events": ev, "missed": ms, "miss_rate": round(ms / ev, 4) if ev else None,
                               "false_warnings": fw, "minutes": round(mi, 3),
                               "false_per_min": round(fw / mi, 3) if mi else None}
        total[mode] = {"clips": len(clips), "events": len(events), "missed": missed,
                       "miss_rate": round(missed / len(events), 4) if events else None,
                       "false_warnings": false, "minutes": round(minutes, 3),
                       "false_per_min": round(false / minutes, 3) if minutes else None,
                       "first_warning_s_median": round(statistics.median(latencies), 3) if latencies else None,
                       "by_zone": zones}
    return total


def print_table(total: dict) -> None:
    def pct(v):
        return "   -" if v is None else f"{v * 100:5.1f}%"

    print(f"{'mode':13} {'events':>6} {'missed':>6} {'miss':>6} {'false':>5} {'min':>6} {'false/min':>9} {'1st, s':>7}")
    for mode, t in total.items():
        first = "-" if t["first_warning_s_median"] is None else f"{t['first_warning_s_median']:.2f}"
        fpm = "-" if t["false_per_min"] is None else f"{t['false_per_min']:.2f}"
        print(f"{mode:13} {t['events']:6} {t['missed']:6} {pct(t['miss_rate']):>6} {t['false_warnings']:5} "
              f"{t['minutes']:6.2f} {fpm:>9} {first:>7}")
    print("\nby zone (events missed / false per minute):")
    zones = sorted({z for t in total.values() for z in t["by_zone"]}, key=safety_config.ZONES.index)
    print(f"{'zone':10} " + " ".join(f"{m:>24}" for m in total))
    for zone in zones:
        cells = []
        for t in total.values():
            row = t["by_zone"].get(zone)
            cells.append("-" if row is None else
                         f"{row['missed']}/{row['events']} {pct(row['miss_rate'])} "
                         f"{'-' if row['false_per_min'] is None else format(row['false_per_min'], '.2f')}/min")
        print(f"{zone:10} " + " ".join(f"{c:>24}" for c in cells))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--app-log", type=Path, help="the app's geo experiment JSONL (GPS, map responses)")
    parser.add_argument("--gpx", type=Path, help="GPS track instead of the app log")
    parser.add_argument("--zones", type=Path, help="extra saved map responses (JSONL with t)")
    parser.add_argument("--events", type=Path, help="labelled events CSV: start_s,end_s,class,note")
    parser.add_argument("--video-start", help="UTC time of the first video frame (ISO or epoch ms)")
    parser.add_argument("--name", help="clip name (default: the video or log file name)")
    parser.add_argument("--manifest", type=Path, help="JSON list of clips")
    parser.add_argument("--from-app-log", type=Path, help="parity: replay the app's logged detections")
    parser.add_argument("--modes", nargs="+", default=["uniform", "geo-threshold", "geo-confirm"],
                        choices=REPLAY_MODES)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--fps", type=float, help="frames per second (default: the app's rate from its log)")
    parser.add_argument("--frame-age-ms", type=float, help="camera-to-result time (default: from the app log)")
    parser.add_argument("--rotate", type=int, default=0, choices=(0, 90, 180, 270))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--pipeline", choices=("dart", "python"),
                        help="video preprocessing; default dart (the app's, needs build/yolo_bridge.exe)")
    parser.add_argument("--gpx-accuracy", type=float, default=5.0, help="metres, when the GPX has no hdop")
    parser.add_argument("--speech-cps", type=float, default=14.0, help="modelled speech rate, characters/s")
    parser.add_argument("--late-s", type=float, default=0.0, help="a warning this late still counts")
    parser.add_argument("--out", type=Path, help="directory for warnings and the summary JSON")
    args = parser.parse_args(argv)
    config = safety_config.load_config()

    if args.from_app_log:
        records = load_jsonl(args.from_app_log)
        frames = frames_from_log(records)
        if not frames:
            print("no frame records in the log", file=sys.stderr)
            return 2
        fixes = gps_from_gpx(args.gpx, args.gpx_accuracy) if args.gpx else gps_from_log(records)
        report = parity(frames, records, config, ZoneTimeline(fixes, zones_from_log(records), config["geo"]),
                        args.speech_cps)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "parity.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                  encoding="utf-8")
        return 0 if report["alerts_identical_rate"] == 1.0 else 1

    if args.manifest:
        base = args.manifest.parent
        clips = json.loads(args.manifest.read_text(encoding="utf-8"))
        for clip in clips:
            for key in ("video", "app_log", "gpx", "zones", "events"):
                if clip.get(key):
                    clip[key] = str((base / clip[key]).resolve())
    else:
        if not (args.video or args.app_log):
            parser.error("--video, --app-log, --manifest or --from-app-log is required")
        clips = [{"name": args.name or (args.video or args.app_log).stem, "video": args.video,
                  "app_log": args.app_log, "gpx": args.gpx, "zones": args.zones, "events": args.events,
                  "video_start": args.video_start}]
    results = [run_clip(clip, args, config) for clip in clips]
    total = aggregate(results, args.modes)
    print_table(total)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "summary.json").write_text(
            json.dumps({"config_classes": config["classes"], "geo": config["geo"], "total": total,
                        "clips": results}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Written: {args.out / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
