"""Dump the app pipeline's detections and the labels of every ROD validation image.

Same model, Dart NV21 preprocessing, decoding (floor 0.10, NMS 0.45, 40 boxes)
as tool/model_quality_gate.py. Before writing, the per-class TP/FP/FN at the
validation-selected thresholds are checked against tool/quality/thresholds.json.
Only the validation split is read; rules are tried on this dump, never on test.

    .venv\\Scripts\\python.exe results/app_improvements/dump_valid.py --out build/valid_dump.jsonl [--model M]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
import model_quality_gate as gate  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-parity", action="store_true", help="for another model: skip the check")
    args = parser.parse_args()
    args.split, args.pipeline, args.all_images, args.image_list = "valid", "dart", True, None

    names = gate.image_names(args)
    floor = min(min(gate.SWEEP), gate.CONFIDENCE) - 1e-6
    rules = gate.app_thresholds()
    counts = {c: [0, 0, 0] for c in rules}  # tp, fp, gt
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as out:
        for name, (output, geometry, truth) in zip(names, gate.inferences(args)):
            width, height = geometry[3], geometry[4]
            predictions = gate.decode(output, *geometry, floor, gate.NMS_IOU, gate.MAX_DETECTIONS)
            for (score, cls, hit) in gate.match(predictions, truth):
                n = gate.CLASS_NAMES[cls]
                if n in rules and score >= rules[n]:
                    counts[n][0 if hit else 1] += 1
            for cls, _ in truth:
                if gate.CLASS_NAMES[cls] in rules:
                    counts[gate.CLASS_NAMES[cls]][2] += 1
            out.write(json.dumps({
                "image": name, "w": width, "h": height,
                "gt": [[gate.CLASS_NAMES[c], [round(v, 1) for v in b]] for c, b in truth],
                "pred": [[gate.CLASS_NAMES[c], round(float(s), 4), [round(float(v), 1) for v in b]]
                         for s, c, b in predictions],
            }) + "\n")
    if not args.no_parity:
        reference = json.loads((ROOT / "tool/quality/thresholds.json").read_text(encoding="utf-8"))["classes"]
        bad = []
        for n, (tp, fp, gt) in counts.items():
            rec = reference[n]["recommended"]
            if rec and abs(rec["threshold"] - rules[n]) < 1e-9 and (tp, fp, gt - tp) != (rec["tp"], rec["fp"], rec["fn"]):
                bad.append((n, (tp, fp, gt - tp), (rec["tp"], rec["fp"], rec["fn"])))
        if bad:
            raise SystemExit(f"parity with thresholds.json failed: {bad}")
        print("parity with tool/quality/thresholds.json: ok")
    print(f"{len(names)} images -> {args.out}")


if __name__ == "__main__":
    main()
