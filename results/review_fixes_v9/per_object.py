"""Earlier warnings of modes B and C counted per object, for the SIST2027 article v9.

    python results/review_fixes_v9/per_object.py --out results/review_fixes_v9/per_object.json

tool/review/geo_modes_replay.py compares track by track. When the box of one
thing is lost for a moment, mode A starts a second track where a lower
threshold keeps one, and the repeated warning of the second track was counted
as a gain of mode B. tool/replay_geocontext.py (compare_objects) joins tracks
that share boxes and compares the first warnings.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "tool" / "review")]

import geo_modes_replay as gm  # noqa: E402
import geo_replay as gr  # noqa: E402
import replay_geocontext as rg  # noqa: E402
import safety_config  # noqa: E402

FIELD = "experiments/field/2026-12-12"
WALKS_WITH_ZONES = [f"{FIELD}/geo-20261212-100236Z.jsonl", f"{FIELD}/geo-20261212-101455Z.jsonl"]


def result(paths, mode, zone=None, zones_dir=None):
    config = safety_config.load_config()
    rows, tracks, per_track = [], 0, 0
    for path in paths:
        records, frames, _, check, zone_of = gm.load(ROOT / path, config, zones_dir)
        rules = gr.log_config(records, config)
        base, other = (gm.Run(frames, zones, gm.MODES[m], rules, check["detail"], check["track_offset"])
                       for m, zones in (("A", lambda f: zone or zone_of(f)), (mode, lambda f: zone or zone_of(f))))
        tracks += sum(o["first_alert"] is not None for o in base.objects.values())
        per_track += sum(r["status"] == "matched" and r["gain_s"] > 0 for r in gm.compare(base, other))
        rows += rg.compare_objects(base, other)
    gains = sorted(r["gain_s"] for r in rows if r["status"] == "matched" and r["gain_s"] > 0)
    return {"warned_in_a": tracks, "warned_in_a_joined": sum(r["status"] != "new" for r in rows),
            "earlier": len(gains), "earlier_track_by_track": per_track,
            "earlier_median_s": round(statistics.median(gains), 3) if gains else None,
            "earlier_max_s": gains[-1] if gains else None,
            "new": sum(r["status"] == "new" for r in rows), "lost": sum(r["status"] == "lost" for r in rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    report = {"three_walks_crossing_everywhere": {m: result(gm.WALKS, m, zone="crossing") for m in "BC"},
              "walks_2026_12_12_map_zones": {m: result(WALKS_WITH_ZONES, m, zones_dir=ROOT / FIELD / "zones")
                                             for m in "BC"}}
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
