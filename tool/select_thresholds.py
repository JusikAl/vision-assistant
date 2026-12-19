"""Write the 21 class thresholds into assets/config/safety_thresholds.json.

Input is the validation sweep of tool/model_quality_gate.py:

    python tool/model_quality_gate.py --tune-thresholds --split valid --all-images
    python tool/select_thresholds.py            # writes the config, prints a table
    python tool/select_thresholds.py --check    # exit 1 if the config is out of date

Each class takes the threshold with the highest F2 on the validation split, on
the grid 0.10..0.70 step 0.05. A tie (same F2 at several thresholds, usually
the same boxes) goes to the lower threshold: F2 already says that a missed
obstacle costs more than a false alarm. The test split is never read here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safety_config import CONFIG_PATH, ROOT, app_key, load_config  # noqa: E402

SWEEP = ROOT / "tool" / "quality" / "thresholds.json"
MODEL = ROOT / "assets" / "models" / "yolo11n_rod.tflite"
GRID = [round(0.10 + 0.05 * i, 2) for i in range(13)]


def select(curve: list[dict], tie: str = "lower") -> dict:
    rows = [row for row in curve if row["f2"] is not None]
    if not rows:
        raise ValueError("no F2 values in the curve")
    best = max(row["f2"] for row in rows)
    ties = [row for row in rows if row["f2"] == best]
    return min(ties, key=lambda r: r["threshold"]) if tie == "lower" else max(ties, key=lambda r: r["threshold"])


def thresholds_from_sweep(sweep: dict, classes: list[str], tie: str) -> dict[str, dict]:
    if sweep.get("split") != "valid":
        raise ValueError(f"sweep must come from the validation split, got {sweep.get('split')!r}")
    by_key = {app_key(name): entry for name, entry in sweep["classes"].items()}
    result = {}
    for key in classes:
        entry = by_key.get(key)
        if entry is None:
            raise ValueError(f"class {key!r} missing from the sweep")
        grid = [row["threshold"] for row in entry["curve"]]
        if [round(t, 2) for t in grid] != GRID:
            raise ValueError(f"{key}: sweep grid {grid} is not 0.10..0.70 step 0.05")
        result[key] = {**select(entry["curve"], tie), "gt": entry["gt"], "previous": entry["current"]["threshold"]}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sweep", type=Path, default=SWEEP)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--tie", choices=("lower", "higher"), default="lower")
    parser.add_argument("--check", action="store_true", help="only verify the config matches the sweep")
    parser.add_argument("--allow-python", action="store_true",
                        help="accept a sweep made with the letterbox() mirror instead of the app's preprocessing")
    args = parser.parse_args()

    sweep = json.loads(args.sweep.read_text(encoding="utf-8"))
    config = load_config(args.config)
    model_sha = hashlib.sha256(MODEL.read_bytes()).hexdigest()
    pipeline = sweep.get("pipeline", "python")
    if pipeline != "dart" and not args.allow_python:
        print(f"Sweep made with the {pipeline!r} preprocessing, not the app's ('dart'). Rerun "
              "model_quality_gate.py --tune-thresholds --pipeline dart, or pass --allow-python.",
              file=sys.stderr)
        return 2
    if sweep["model_sha256"] != model_sha:
        print(f"Sweep was made for model {sweep['model_sha256'][:12]}, the app has {model_sha[:12]}. "
              "Rerun the sweep first.", file=sys.stderr)
        return 2
    chosen = thresholds_from_sweep(sweep, sorted(config["classes"]), args.tie)
    if len(chosen) != 21:
        print(f"Expected 21 warning classes, found {len(chosen)}", file=sys.stderr)
        return 2

    print(f"{'class':16} {'gt':>5} {'old':>5} {'new':>5}   F2     R      P")
    for key, row in sorted(chosen.items(), key=lambda kv: -kv[1]["gt"]):
        print(f"{key:16} {row['gt']:5} {row['previous']:5.2f} {row['threshold']:5.2f}   "
              f"{row['f2']:.3f}  {row['recall']:.3f}  {row['precision']:.3f}")

    new_classes = {key: row["threshold"] for key, row in sorted(chosen.items())}
    # "photos": the square ROD photos; "portrait 9:16 crops": --portrait.
    frames = sweep.get("frames", "photos")
    stale = new_classes != config["classes"] or config["model_sha256"] != model_sha \
        or config["selection"].get("tie") != args.tie or config["selection"].get("pipeline") != pipeline \
        or config["selection"].get("frames", "photos") != frames
    if args.check:
        print("config is up to date" if not stale else "config is OUT OF DATE")
        return 1 if stale else 0
    config["classes"] = new_classes
    config["model_sha256"] = model_sha
    config["selection"] = {"split": "valid", "metric": "F2", "grid": [0.10, 0.70, 0.05], "tie": args.tie,
                           "pipeline": pipeline,
                           **({} if frames == "photos" else {"frames": frames}),
                           "source": args.sweep.relative_to(ROOT).as_posix()
                           if args.sweep.is_relative_to(ROOT) else str(args.sweep)}
    text = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    args.config.write_text(text, encoding="utf-8")
    print(f"Written: {args.config}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
