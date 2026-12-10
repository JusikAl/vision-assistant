"""Model x threshold rule on the cleaned ROD test (one run per model).

Input: the STEM.json of `tool/model_quality_gate.py --tables` (app pipeline:
NV21, the app's preprocessing, decode 0.10, NMS IoU 0.45, at most 40 boxes),
which holds every warning class at every grid threshold. Nothing is chosen on
the test here: the rules are

  f2_valid     per-class thresholds chosen by F2 on the validation split
               (the model's own sweep from --tune-thresholds, tie -> lower,
               tool/select_thresholds.select)
  uniform_025  one threshold 0.25 for every class (the Ultralytics default)

Rows: misses of people and of all 21 warning classes (micro), precision,
recall, false detections per image, plus mAP50 / mAP50-95 of the run.

    python tool/review/table2_rules.py --out results/review_fixes/table2_rules.csv \\
        --model YOLO11n tool/quality/test_final.json tool/quality/thresholds.json \\
        [--model YOLO26n tool/quality/test_final_yolo26n.json tool/quality/thresholds_yolo26n.json]
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
from select_thresholds import select  # noqa: E402

UNIFORM = 0.25


def rows_for(name: str, test_path: Path, valid_path: Path) -> list[dict]:
    test = json.loads(test_path.read_text(encoding="utf-8"))
    valid = json.loads(valid_path.read_text(encoding="utf-8"))
    if test["split"] != "test" or valid["split"] != "valid":
        raise SystemExit(f"{name}: need a test run and a validation sweep")
    if test["model_sha256"] != valid["model_sha256"]:
        raise SystemExit(f"{name}: the test run and the validation sweep are of different models")
    chosen = {cls: select(valid["classes"][cls]["curve"])["threshold"] for cls in test["curves"]}
    out = []
    for rule, thresholds in (("f2_valid", chosen), ("uniform_025", {c: UNIFORM for c in test["curves"]})):
        picked = {cls: next(r for r in test["curves"][cls] if abs(r["threshold"] - thresholds[cls]) < 1e-9)
                  for cls in test["curves"]}
        tp = sum(r["tp"] for r in picked.values())
        fp = sum(r["fp"] for r in picked.values())
        fn = sum(r["fn"] for r in picked.values())
        person = picked["Person"]
        out.append({"model": name, "rule": rule, "person_threshold": thresholds["Person"],
                    "person_missed_pct": round(100 * person["fn"] / (person["tp"] + person["fn"]), 1),
                    "all21_missed_pct": round(100 * fn / (tp + fn), 1),
                    "all21_precision": round(tp / (tp + fp), 3), "all21_recall": round(tp / (tp + fn), 3),
                    "all21_fp_per_image": round(fp / test["images"], 3),
                    "map50_25cls": test["map_all_classes"]["map50"],
                    "map50_95_25cls": test["map_all_classes"]["map50_95"],
                    "images": test["images"], "pipeline": test["pipeline"], "model_sha256": test["model_sha256"][:12]})
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", nargs=3, action="append", required=True, metavar=("NAME", "TEST", "VALID"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    rows = [row for name, test, valid in args.model for row in rows_for(name, Path(test), Path(valid))]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
