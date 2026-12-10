"""Table III with validation and test F2 apart, including the 0.10 row.

Validation curve: tool/quality/thresholds.json (split valid, dart pipeline,
the sweep that chose the thresholds). Test curve: tool/quality/test_final.json
(cleaned test, 1229 images, run once after the thresholds were fixed).
Nothing is tuned here; both files are read as they are.

    python tool/review/table3_person.py --out results/review_fixes/table3_person.csv
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROWS = (0.10, 0.15, 0.25, 0.35, 0.45, 0.60)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    valid = json.loads((ROOT / "tool/quality/thresholds.json").read_text(encoding="utf-8"))
    test = json.loads((ROOT / "tool/quality/test_final.json").read_text(encoding="utf-8"))
    assert valid["split"] == "valid" and test["split"] == "test"
    assert valid["model_sha256"] == test["model_sha256"]
    valid_curve = {round(r["threshold"], 2): r for r in valid["classes"]["Person"]["curve"]}
    test_curve = {round(r["threshold"], 2): r for r in test["curves"]["Person"]}
    table = []
    for t in ROWS:
        v, s = valid_curve[t], test_curve[t]
        table.append({"threshold": t, "precision_test": s["precision"], "recall_test": s["recall"],
                      "f2_valid": round(v["f2"], 3), "f2_test": round(s["f2"], 3),
                      "missed_pct_test": round(100 * s["fn"] / (s["tp"] + s["fn"]), 1),
                      "fp_per_image_test": s["fp_per_image"], "tp": s["tp"], "fp": s["fp"], "fn": s["fn"]})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    for row in table:
        print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
