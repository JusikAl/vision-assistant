"""Sensitivity of the geo-context comparison to the zone radius (two walks of 2026-12-12).

Runs tool/review/geo_modes_replay.py --real-zones on the same two logs and the
same map data (experiments/field/2026-12-12/zones, OpenStreetMap fetched after
the walk with 60 m queries) with the zone radius set to 10, 15, 20 and 30 m.
30 m is the app's value; the run at 30 m must equal
experiments/field/2026-12-12/geo_modes_real/geo_modes.json (the article's numbers).

The radius is chosen here on the same walks it is evaluated on: a sensitivity
check, not a tuned setting.

    .venv\\Scripts\\python.exe results/old_data_analysis/geo_radius.py --out results/old_data_analysis/geo_radius
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
sys.path.insert(0, str(ROOT / "tool" / "review"))
import safety_config  # noqa: E402
import geo_modes_replay as gm  # noqa: E402

LOGS = ["experiments/field/2026-12-12/geo-20261212-100236Z.jsonl",
        "experiments/field/2026-12-12/geo-20261212-101455Z.jsonl"]
ZONES = ROOT / "experiments/field/2026-12-12/zones"
REFERENCE = ROOT / "experiments/field/2026-12-12/geo_modes_real/geo_modes.json"
RADII = (10, 15, 20, 30)


def run(radius: float, out: Path) -> dict:
    original = safety_config.load_config

    def patched(*args, **kwargs):
        config = original(*args, **kwargs)
        return {**config, "geo": {**config["geo"], "radius_m": radius}}

    gm.safety_config.load_config = patched
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            gm.main(["--out", str(out), "--logs", *LOGS, "--real-zones", "--zones-dir", str(ZONES)])
    finally:
        gm.safety_config.load_config = original
    return json.loads((out / "geo_modes.json").read_text(encoding="utf-8"))


def brief(report: dict) -> dict:
    frames = {}
    for log in report["logs"]:
        for zone, n in log["zone_used"].items():
            frames[zone] = frames.get(zone, 0) + n
    modes = {}
    for m in report["modes"]:
        row = {k: m.get(k) for k in ("objects_warned", "earlier", "new_objects", "lost_objects",
                                     "single_frame", "single_frame_checked") if k in m}
        if "by_place" in m:
            row["in_zone"] = m["by_place"].get("zone")
        modes[m["mode"]] = row
    return {"frames_by_zone": frames, "modes": modes}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    for radius in RADII:
        report = run(radius, args.out / f"r{radius}")
        results[f"{radius} m"] = brief(report)
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    if brief(reference) != results["30 m"]:
        raise SystemExit("the 30 m run differs from geo_modes_real/geo_modes.json")
    summary = {"logs": LOGS, "zones": str(ZONES.relative_to(ROOT)).replace("\\", "/"),
               "check": "30 m equals geo_modes_real/geo_modes.json", "by_radius": results}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
