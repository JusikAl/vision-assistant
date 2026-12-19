"""Misses on the cleaned ROD test split, sliced by ground-truth box size and position.

Same model, preprocessing (the app's Dart NV21 code), decoding and matching as the
one-time run in tool/quality/test_final.json; thresholds are the app's, selected
on validation. Nothing is selected here: the script first checks that its
per-class TP/FP/FN equal test_final.json, then only splits the same counts.

Slices (fixed before looking at the result; the size bins are the ones of
docs/tz13_report.md):
  size   small < 1 % of the image area, medium 1-15 %, large >= 15 %
  centre box centre in the middle third of the image width (the path ahead)
Box size is not a distance measurement.

Run from the repository root:
  .venv\\Scripts\\python.exe results/old_data_analysis/size_slices.py --out results/old_data_analysis/size_slices.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import model_quality_gate as gate  # noqa: E402

TEST_FINAL = ROOT / "tool" / "quality" / "test_final.json"


def match_with_index(predictions, truth):
    """gate.match(), but also returns which ground-truth box each prediction took."""
    used, result = set(), []
    for score, cls, box in predictions:
        best, best_iou = None, gate.MATCH_IOU
        for j, (gt_cls, gt_box) in enumerate(truth):
            if j in used or gt_cls != cls:
                continue
            overlap = gate.iou(box, gt_box)
            if overlap >= best_iou:
                best, best_iou = j, overlap
        if best is not None:
            used.add(best)
        result.append((score, cls, best))
    return result


def size_bin(area):
    return "small" if area < 0.01 else "medium" if area < 0.15 else "large"


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [max(0.0, round(c - h, 4)), min(1.0, round(c + h, 4))]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.split, args.pipeline, args.all_images = "test", "dart", True
    args.image_list = ROOT / "tool/quality/test_clean.txt"

    reference = json.loads(TEST_FINAL.read_text(encoding="utf-8"))
    rules = gate.app_thresholds()
    ref_rows = {r["class"]: r for r in reference["table4"] if not r["class"].startswith("all")}
    if {c: rules[c] for c in ref_rows} != {c: r["threshold"] for c, r in ref_rows.items()}:
        raise SystemExit("class thresholds differ from test_final.json")
    proto = reference["protocol"]["app_decode"]
    if (gate.CONFIDENCE, gate.NMS_IOU, gate.MAX_DETECTIONS) != (proto["confidence"], proto["nms_iou"],
                                                                 proto["max_detections"]):
        raise SystemExit("decoding differs from test_final.json")

    floor = min(min(gate.SWEEP), gate.CONFIDENCE) - 1e-6
    gt_rows, fp_counts = [], {c: 0 for c in rules}
    for index, (output, geometry, truth) in enumerate(gate.inferences(args)):
        width, height = geometry[3], geometry[4]
        matched = match_with_index(gate.decode(output, *geometry, floor, gate.NMS_IOU, gate.MAX_DETECTIONS), truth)
        hit_score = {}
        for score, cls, j in matched:
            name = gate.CLASS_NAMES[cls]
            if j is not None:
                hit_score[j] = score
            elif name in rules and score >= rules[name]:
                fp_counts[name] += 1
        for j, (cls, box) in enumerate(truth):
            name = gate.CLASS_NAMES[cls]
            if name not in rules:
                continue
            area = (box[2] - box[0]) * (box[3] - box[1]) / (width * height)
            centre_x = (box[0] + box[2]) / 2 / width
            gt_rows.append({"image": index, "class": name, "area": round(area, 5),
                            "size": size_bin(area), "centre": 1 / 3 <= centre_x <= 2 / 3,
                            "detected": hit_score.get(j, -1) >= rules[name]})

    # Parity with the one-time run: per class TP, FN and FP at the app threshold.
    mismatches = []
    for name, ref in ref_rows.items():
        rows = [r for r in gt_rows if r["class"] == name]
        tp = sum(r["detected"] for r in rows)
        got = (tp, len(rows) - tp, fp_counts[name])
        want = (ref["tp"], ref["fn"], ref["fp"])
        if got != want:
            mismatches.append({"class": name, "got_tp_fn_fp": got, "test_final_tp_fn_fp": want})
    if mismatches:
        print(json.dumps(mismatches, indent=2), file=sys.stderr)
        raise SystemExit("parity with test_final.json failed")

    def slice_counts(rows):
        n = len(rows)
        missed = sum(not r["detected"] for r in rows)
        return {"gt": n, "missed": missed, "missed_share": round(missed / n, 4) if n else None,
                "missed_ci95": wilson(missed, n)}

    def table(rows):
        out = {"all": slice_counts(rows)}
        for size in ("small", "medium", "large"):
            out[size] = slice_counts([r for r in rows if r["size"] == size])
        out["medium_or_large"] = slice_counts([r for r in rows if r["size"] != "small"])
        out["centre"] = slice_counts([r for r in rows if r["centre"]])
        out["side"] = slice_counts([r for r in rows if not r["centre"]])
        for size in ("medium", "large"):
            out[f"{size}_centre"] = slice_counts([r for r in rows if r["size"] == size and r["centre"]])
        out["medium_or_large_centre"] = slice_counts(
            [r for r in rows if r["size"] != "small" and r["centre"]])
        return out

    report = {
        "source": "cleaned ROD test split (tool/quality/test_clean.txt), same pipeline as tool/quality/test_final.json",
        "parity_with_test_final": "per-class TP, FN and FP equal for all classes",
        "images": reference["images"],
        "thresholds": rules,
        "slices": {"size": "small < 0.01 of image area, medium 0.01-0.15, large >= 0.15",
                   "centre": "box centre x in [1/3, 2/3] of image width"},
        "person": table([r for r in gt_rows if r["class"] == "Person"]),
        "all_warning_classes": table(gt_rows),
        "per_class_by_size": {
            name: {size: slice_counts([r for r in gt_rows if r["class"] == name and r["size"] == size])
                   for size in ("small", "medium", "large")}
            for name in sorted(rules)},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for key in ("person", "all_warning_classes"):
        print(key)
        for name, row in report[key].items():
            print(f"  {name:24} {row['missed']:4}/{row['gt']:<5} {row['missed_share']}  {row['missed_ci95']}")


if __name__ == "__main__":
    main()
