"""Time from the first camera frame of an object to its spoken warning.

The field logs (experiments/field/...) hold every frame's detections and every
warning the phone spoke (type "speech", with the track ids of its evidence).
The app's tracks are rebuilt by replaying the logged detections through the
Python port of the safety loop (tool/geo_replay.py parity: alerts identical
frame by frame, track ids shifted by the logged offset). For every track the
phone spoke about, the first speech counts:

    delay = speech time - camera time of the track's first frame

A track starts on the first frame whose box passes tau(c) (or tau(c, z)), so
the delay includes confirmation, the speech queue and cooldowns, but not the
frames where the object was below the threshold. Distance at walking speed
1.4 m/s. Only pedestrian logs (the bus log is excluded).

    python tool/review/time_to_warning.py --out results/review_fixes/time_to_warning.json
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import geo_replay as gr  # noqa: E402
import safety_config  # noqa: E402

WALKS = ["experiments/field/2026-12-09/geo-20261209-084558Z.jsonl",
         "experiments/field/2026-12-10/geo-20261210-113428Z.jsonl",
         "experiments/field/2026-12-10/geo-20261210-113600Z.jsonl"]
SPEED = 1.4


def pct(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def stats(delays):
    if not delays:
        return {"n": 0}
    return {"n": len(delays), "median_s": round(statistics.median(delays), 2), "p90_s": round(pct(delays, 0.9), 2),
            "max_s": round(max(delays), 2), "median_m": round(statistics.median(delays) * SPEED, 2),
            "p90_m": round(pct(delays, 0.9) * SPEED, 2)}


def log_delays(path: Path, config: dict) -> dict:
    records = gr.load_jsonl(path)
    frames = gr.frames_from_log(records)
    fixes = gr.gps_from_log(records)
    report = gr.parity(frames, records, config, gr.ZoneTimeline(fixes, gr.zones_from_log(records), config["geo"]), 14.0)
    if report["alerts_identical_rate"] != 1.0:
        raise SystemExit(f"{path}: replay differs from the app ({report['alerts_identical_rate']})")
    zone = {f.seq: (f.logged or {}).get("zone", "other") for f in frames}
    result = gr.replay(frames, lambda f: zone[f.seq], report["mode"], config, 14.0, report["detail"],
                       report["track_offset"])
    first_camera = {}
    for replayed in result["frames"]:
        for track, at in replayed["tracks"].items():
            first_camera.setdefault(track, at / 1000)  # loop clock, ms (ids already offset)
    delays, spoken = [], set()
    rows = []
    for r in records:
        if r.get("type") != "speech":
            continue
        for e in r.get("evidence") or []:
            track = e.get("track")
            if track is None or track in spoken or track not in first_camera:
                continue
            spoken.add(track)
            delay = (r["mono_ms"] - first_camera[track]) / 1000
            delays.append(delay)
            rows.append({"track": track, "class": e["c"], "key": r["key"], "priority": r["priority"],
                         "delay_s": round(delay, 3)})
    confirmed = {t for replayed in result["frames"] for ts in replayed["evidence_tracks"] for t in ts}
    return {"log": str(path.relative_to(ROOT)), "detail": report["detail"], "track_offset": report["track_offset"],
            "speech_events": sum(1 for r in records if r.get("type") == "speech"),
            "tracks_spoken": len(spoken), "tracks_confirmed_never_spoken": len(confirmed) - len(spoken),
            **stats(delays), "tracks": rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = safety_config.load_config()
    logs = [log_delays(ROOT / p, config) for p in WALKS]
    delays = [t["delay_s"] for log in logs for t in log["tracks"]]
    p1 = [t["delay_s"] for log in logs for t in log["tracks"] if t["priority"] == 1]
    report = {"speed_m_s": SPEED, "all_walks": stats(delays), "p1_only": stats(p1), "logs": logs}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for log in logs:
        print(log["log"], {k: v for k, v in log.items() if k not in ("tracks", "log")})
    print("all", report["all_walks"], "P1", report["p1_only"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
