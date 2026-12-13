"""Numbers of the two walks with map zones (2026-12-12) and of all field logs for the article.

    python results/review_fixes_v8/field_zones.py --out results/review_fixes_v8/field_zones.json

Zones: one OpenStreetMap (Overpass) answer for the district, downloaded after
the walks (experiments/field/2026-12-12/osm_area.json), cut to each GPS point
by tool/geo_fetch_zones.py --area. Mode comparison: geo_modes_real/ there,
written by tool/review/geo_modes_replay.py --real-zones --zones-dir zones.
No video and no event labels: "confirmed in the next frame" is a proxy.
"""
import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WALK = ROOT / "experiments" / "field" / "2026-12-12"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    modes = json.loads((WALK / "geo_modes_real" / "geo_modes.json").read_text(encoding="utf-8"))
    by_mode = {m["mode"]: m for m in modes["modes"]}
    zones = Counter()
    for log in modes["logs"]:
        zones.update(log["zone_used"])
    frames = sum(zones.values())
    with (WALK / "geo_modes_real" / "objects.csv").open(encoding="utf-8") as stream:
        new = [r for r in csv.DictReader(stream) if r["mode"] == "C" and r["status"] == "new"]
    single = Counter(r["single_frame_x"] for r in new)

    logs = []
    for path in sorted((ROOT / "experiments" / "field").glob("*/geo-*.jsonl")):
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        f = [r for r in records if r["type"] == "frame"]
        span = (f[-1]["mono_ms"] - f[0]["mono_ms"]) / 1000
        logs.append({"log": path.name, "frames": len(f), "last_frame_s": round(f[-1]["mono_ms"] / 1000, 1),
                     "frame_age_median_ms": round(statistics.median(r["frame_age_ms"] for r in f), 1),
                     "results_per_s": round((len(f) - 1) / span, 2),
                     "over_1500_ms_share": round(sum(r["frame_age_ms"] > 1500 for r in f) / len(f), 3)})
    report = {
        "walks_with_zones": {
            "frames": frames, "zones": dict(zones), "in_zone_share": round(1 - zones["other"] / frames, 4),
            "objects_A": by_mode["A"]["objects_warned"],
            "B": {k: by_mode["B"][k] for k in ("objects_warned", "earlier", "new_objects", "lost_objects")},
            "C": {k: by_mode["C"][k] for k in ("objects_warned", "earlier", "new_objects", "lost_objects")},
            "C_new_not_in_next_frame": single["True"], "C_new_in_next_frame": single["False"],
            "C_new_next_frame_unknown": single[""],
            "C_new_classes": dict(Counter(r["class"] for r in new)),
        },
        "all_logs": logs,
        "logs_2_to_4_per_s": sum(2 <= x["results_per_s"] <= 4 for x in logs),
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
