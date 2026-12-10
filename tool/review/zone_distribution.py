"""Zone of every frame in the field logs: as the phone decided it, and as it
would have been with map data (zones fetched after the walk).

  logged     the zone and its reason written by the app on each frame
             (no map data, stale GPS, ...); the phone builds of 2026-12-09/10
             had no cloud key, so they never received map data
  with_maps  only with --zones DIR holding <log name>.zones.jsonl from
             tool/geo_fetch_zones.py: the zone the app's rules give for the
             frame's GPS fix (tool/geo_replay.py ZoneTimeline, same limits:
             fix age 10 s, accuracy 50 m, data age 30 s)

The bus log is reported but left out of the pedestrian totals.

    python tool/review/zone_distribution.py --out results/review_fixes/zone_distribution.json [--zones DIR]
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import geo_replay as gr  # noqa: E402
import safety_config  # noqa: E402

LOGS = [("experiments/field/2026-12-09/geo-20261209-084558Z.jsonl", "walk"),
        ("experiments/field/2026-12-09/geo-20261209-085452Z.jsonl", "bus"),
        ("experiments/field/2026-12-10/geo-20261210-113428Z.jsonl", "walk"),
        ("experiments/field/2026-12-10/geo-20261210-113600Z.jsonl", "walk")]


def shares(counter: Counter) -> dict:
    total = sum(counter.values())
    return {k: {"frames": v, "share": round(v / total, 4)} for k, v in counter.most_common()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--zones", type=Path, help="folder with <log>.zones.jsonl from tool/geo_fetch_zones.py")
    args = parser.parse_args(argv)
    config = safety_config.load_config()
    report, walk_logged, walk_maps = {"logs": []}, Counter(), Counter()
    for path, kind in LOGS:
        records = gr.load_jsonl(ROOT / path)
        frames = [r for r in records if r.get("type") == "frame"]
        logged = Counter(r.get("zone", "other") for r in frames)
        reasons = Counter(f"{r.get('zone', 'other')}:{r.get('zone_reason')}" for r in frames)
        entry = {"log": path, "kind": kind, "frames": len(frames),
                 "duration_s": round((frames[-1]["t"] - frames[0]["t"]) / 1000, 1),
                 "map_requests": Counter((r.get("error") or "ok") for r in records if r.get("type") == "zones"),
                 "logged_zone": shares(logged), "logged_reason": shares(reasons)}
        zones_file = args.zones / f"{Path(path).stem}.zones.jsonl" if args.zones else None
        if zones_file and zones_file.is_file():
            extra = [(gr.parse_time_ms(r["t"]), gr.features_from(r.get("response") or r))
                     for r in gr.load_jsonl(zones_file)]
            timeline = gr.ZoneTimeline(gr.gps_from_log(records), extra, config["geo"])
            maps = Counter(timeline.at(r["t"])[0] for r in frames)
            entry["with_maps"] = shares(maps)
            if kind == "walk":
                walk_maps.update(maps)
        if kind == "walk":
            walk_logged.update(logged)
        report["logs"].append(entry)
    report["walks_logged_zone"] = shares(walk_logged)
    if walk_maps:
        report["walks_with_maps"] = shares(walk_maps)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for e in report["logs"]:
        print(e["log"], e["kind"], e["frames"], e["logged_reason"], e.get("with_maps", ""))
    print("walks, logged:", report["walks_logged_zone"], "with maps:", report.get("walks_with_maps", "not fetched"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
