"""Where the time from the first camera frame of an object to its warning goes.

Same tracks and the same delay as tool/review/time_to_warning.py (the article's
1.24 s for the three earlier walks); the two walks of 2026-12-12 are a second
group. For every spoken track the delay is split into three parts that add up
to it exactly:

  frame_age   camera frame -> safety-loop result of the track's first frame
              (capture, queue to the model, inference, decoding)
  confirm     that result -> the result in which the track first backs an alert
              (2 of 3 frames, at least 120 ms apart)
  to_speech   that result -> the logged speech record (speech queue: another
              phrase talking, priority, cooldown of the same phrase)

The logged speech time is when the app hands the phrase to the speech engine;
the engine's own start-up time is not in the logs.

Tracks that backed an alert but were never named in a speech record are put in
one of three groups:
  same_phrase_cooldown  a phrase with the same key was spoken within the
                        key's cooldown before or while the track was alerted
  one_alert_frame       backed an alert in a single result only
  other                 anything else

    .venv\\Scripts\\python.exe results/old_data_analysis/latency_breakdown.py --out results/old_data_analysis/latency_breakdown.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import geo_replay as gr  # noqa: E402
import safety_config  # noqa: E402

GROUPS = {
    "article_three_walks": ["experiments/field/2026-12-09/geo-20261209-084558Z.jsonl",
                            "experiments/field/2026-12-10/geo-20261210-113428Z.jsonl",
                            "experiments/field/2026-12-10/geo-20261210-113600Z.jsonl"],
    "walks_2026_12_12": ["experiments/field/2026-12-12/geo-20261212-100236Z.jsonl",
                         "experiments/field/2026-12-12/geo-20261212-101455Z.jsonl"],
}
PRIORITY_NAME = {1: "P3", 2: "P2", 3: "P1", 4: "P0"}


def pct(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def stats(values):
    if not values:
        return {"n": 0}
    return {"n": len(values), "median_s": round(statistics.median(values), 3),
            "mean_s": round(statistics.fmean(values), 3), "p90_s": round(pct(values, 0.9), 3)}


def analyse(path: Path, config: dict) -> dict:
    records = gr.load_jsonl(path)
    frames = gr.frames_from_log(records)
    fixes = gr.gps_from_log(records)
    report = gr.parity(frames, records, config, gr.ZoneTimeline(fixes, gr.zones_from_log(records), config["geo"]), 14.0)
    if report["alerts_identical_rate"] != 1.0:
        raise SystemExit(f"{path}: replay differs from the app ({report['alerts_identical_rate']})")
    cfg = gr.log_config(records, config)
    zone = {f.seq: (f.logged or {}).get("zone", "other") for f in frames}
    result = gr.replay(frames, lambda f: zone[f.seq], report["mode"], cfg, 14.0, report["detail"],
                       report["track_offset"])

    first_result, first_camera, first_alert, alert_frames, alert_keys = {}, {}, {}, {}, {}
    for frame, replayed in zip(frames, result["frames"]):
        loop_ms = frame.loop_us / 1000
        for track, at in replayed["tracks"].items():
            if track not in first_result:
                first_result[track] = loop_ms
                first_camera[track] = at / 1000
        for alert, tracks in zip(replayed["alerts"], replayed["evidence_tracks"]):
            for track in tracks:
                first_alert.setdefault(track, loop_ms)
                alert_frames.setdefault(track, set()).add(frame.seq)
                alert_keys.setdefault(track, []).append((loop_ms, alert["key"], alert["priority"]))

    speeches = [r for r in records if r.get("type") == "speech"]
    spoken, rows = set(), []
    for r in speeches:
        for e in r.get("evidence") or []:
            track = e.get("track")
            if track is None or track in spoken or track not in first_camera:
                continue
            spoken.add(track)
            parts = {"frame_age_s": (first_result[track] - first_camera[track]) / 1000,
                     "confirm_s": (first_alert.get(track, r["mono_ms"]) - first_result[track]) / 1000,
                     "to_speech_s": (r["mono_ms"] - first_alert.get(track, r["mono_ms"])) / 1000}
            total = (r["mono_ms"] - first_camera[track]) / 1000
            assert abs(sum(parts.values()) - total) < 1e-6
            rows.append({"track": track, "class": e["c"], "key": r["key"], "priority": r["priority"],
                         "delay_s": round(total, 3), **{k: round(v, 3) for k, v in parts.items()}})

    cooldown_ms = {p: s * 1000 for p, s in cfg["safety_loop"]["cooldown_s"].items()}
    unspoken = []
    for track in sorted(set(first_alert) - spoken):
        seen = alert_keys[track]
        start, end = seen[0][0], seen[-1][0]
        same = any(s["key"] == key and start - cooldown_ms[PRIORITY_NAME.get(priority, "P3")] <= s["mono_ms"] <= end
                   for _, key, priority in seen for s in speeches)
        reason = ("same_phrase_cooldown" if same else
                  "one_alert_frame" if len(alert_frames[track]) == 1 else "other")
        unspoken.append({"track": track, "keys": sorted({k for _, k, _ in seen}),
                         "alert_frames": len(alert_frames[track]), "reason": reason})
    return {"log": str(path.relative_to(ROOT)).replace("\\", "/"), "tracks": rows, "unspoken": unspoken}


def summarise(logs):
    rows = [t for log in logs for t in log["tracks"]]
    unspoken = [u for log in logs for u in log["unspoken"]]
    reasons = {}
    for u in unspoken:
        reasons[u["reason"]] = reasons.get(u["reason"], 0) + 1
    return {
        "spoken_tracks": len(rows),
        "alerted_tracks": len(rows) + len(unspoken),
        "delay": stats([t["delay_s"] for t in rows]),
        "frame_age": stats([t["frame_age_s"] for t in rows]),
        "confirm": stats([t["confirm_s"] for t in rows]),
        "to_speech": stats([t["to_speech_s"] for t in rows]),
        "to_speech_over_0_5_s": sum(t["to_speech_s"] > 0.5 for t in rows),
        "unspoken_reasons": reasons,
        "logs": logs,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = safety_config.load_config()
    report = {name: summarise([analyse(ROOT / p, config) for p in paths]) for name, paths in GROUPS.items()}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, group in report.items():
        print(name, "spoken", group["spoken_tracks"], "of alerted", group["alerted_tracks"])
        for part in ("delay", "frame_age", "confirm", "to_speech"):
            print(f"  {part:10}", group[part])
        print("  to_speech > 0.5 s:", group["to_speech_over_0_5_s"], " unspoken:", group["unspoken_reasons"])


if __name__ == "__main__":
    main()
