"""What the false detections on the ROD validation split are, and what simple rules would remove.

Reads build/valid_dump.jsonl (dump_valid.py). Validation only.

1. Kinds of false positives at the app thresholds, per warning class:
   other_hazard   overlaps (IoU >= 0.5) an unmatched or matched box of another
                  warning class: the user still hears about a real obstacle
   duplicate      overlaps a box of the same class already matched
   scene_class    overlaps a road, building, crosswalk or traffic-sign box
   background     overlaps nothing labelled
2. Candidate rules, each scored by TP lost and FP removed at the app thresholds:
   stairs_on_crosswalk  drop a stairs box when a crosswalk box (score >= c)
                        covers >= 50 % of it
   min_score_<class>    the class threshold raised to the precision-floor value

    .venv\\Scripts\\python.exe results/app_improvements/fp_analysis.py --dump build/valid_dump.jsonl --out results/app_improvements/fp_analysis.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import model_quality_gate as gate  # noqa: E402

SCENE = {"Road", "Building", "Pedestrian crosswalk", "Traffic sign"}


def iou(a, b):
    return gate.iou(a, b)


def covered(inner, outer):
    ix = max(0.0, min(inner[2], outer[2]) - max(inner[0], outer[0]))
    iy = max(0.0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return ix * iy / area if area > 0 else 0.0


def match(preds, gt):
    """gate.match on (score, class, box) lists; returns per prediction the GT index or None."""
    used, out = set(), []
    for name, score, box in sorted(preds, key=lambda p: -p[1]):
        best, best_iou = None, gate.MATCH_IOU
        for j, (g_name, g_box) in enumerate(gt):
            if j in used or g_name != name:
                continue
            o = iou(box, g_box)
            if o >= best_iou:
                best, best_iou = j, o
        if best is not None:
            used.add(best)
        out.append((name, score, box, best))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dump", type=Path, default=ROOT / "build/valid_dump.jsonl")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rules = gate.app_thresholds()
    images = [json.loads(line) for line in args.dump.read_text(encoding="utf-8").splitlines()]

    kinds = {c: {"tp": 0, "other_hazard": 0, "duplicate": 0, "scene_class": 0, "background": 0, "gt": 0} for c in rules}
    crosswalk_rule = {c: {"tp_lost": 0, "fp_removed": 0} for c in (0.10, 0.25, 0.40)}
    stairs_total = {"tp": 0, "fp": 0}
    for im in images:
        gt = [(n, b) for n, b in im["gt"]]
        for n, _ in gt:
            if n in rules:
                kinds[n]["gt"] += 1
        matched = match([tuple(p) for p in im["pred"]], gt)
        crosswalks = [(s, b) for n, s, b in im["pred"] if n == "Pedestrian crosswalk"]
        for name, score, box, j in matched:
            if name not in rules or score < rules[name]:
                continue
            k = kinds[name]
            if j is not None:
                k["tp"] += 1
            elif any(g_name != name and g_name in rules and iou(box, g_box) >= 0.5 for g_name, g_box in gt):
                k["other_hazard"] += 1
            elif any(g_name == name and iou(box, g_box) >= 0.5 for g_name, g_box in gt):
                k["duplicate"] += 1
            elif any(g_name in SCENE and iou(box, g_box) >= 0.3 for g_name, g_box in gt):
                k["scene_class"] += 1
            else:
                k["background"] += 1
            if name == "Stairs":
                stairs_total["tp" if j is not None else "fp"] += 1
                for c, r in crosswalk_rule.items():
                    if any(s >= c and covered(box, b) >= 0.5 for s, b in crosswalks):
                        r["tp_lost" if j is not None else "fp_removed"] += 1

    rows = {}
    for c, k in kinds.items():
        fp = k["other_hazard"] + k["duplicate"] + k["scene_class"] + k["background"]
        rows[c] = {**k, "fp": fp,
                   "precision": round(k["tp"] / (k["tp"] + fp), 4) if k["tp"] + fp else None,
                   "precision_any_hazard": round((k["tp"] + k["other_hazard"]) / (k["tp"] + fp), 4) if k["tp"] + fp else None}
    report = {"split": "valid", "images": len(images), "thresholds": rules, "fp_kinds": rows,
              "stairs_at_app_threshold": stairs_total, "stairs_on_crosswalk_rule": crosswalk_rule}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{'class':16} {'gt':>5} {'tp':>5} {'fp':>5} {'oth':>5} {'dup':>4} {'scene':>5} {'bg':>5}  P     P_any")
    for c, r in sorted(rows.items(), key=lambda kv: -kv[1]["fp"]):
        print(f"{c:16} {r['gt']:>5} {r['tp']:>5} {r['fp']:>5} {r['other_hazard']:>5} {r['duplicate']:>4} "
              f"{r['scene_class']:>5} {r['background']:>5}  {r['precision']}  {r['precision_any_hazard']}")
    print("stairs", stairs_total, "crosswalk rule", crosswalk_rule)


if __name__ == "__main__":
    main()
