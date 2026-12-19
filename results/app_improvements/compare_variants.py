"""Compare model variants on the ROD validation split, each at its own F2 thresholds.

Input: tool/model_quality_gate.py --tune-thresholds outputs (the current model's
tool/quality/thresholds.json and one per variant). Every variant's per-class
thresholds are selected by F2 on validation, as for the current model, so the
rows compare what each model gives at its best operating point. Test is not read.

Speed: median TFLite invoke time on this PC (XNNPACK, 4 threads, 50 runs after
5 warm-up). Only the ratio between variants means anything; the phone is slower.

    .venv\\Scripts\\python.exe results/app_improvements/compare_variants.py --out results/app_improvements/variants.json \\
        current=tool/quality/thresholds.json:assets/models/yolo11n_rod.tflite \\
        416=build/model_variants/thr_e416.json:build/model_variants/rod_e416.tflite ...
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEY = ["Person", "Car", "Stairs", "Bus", "Truck", "Motorcycle", "Tree", "Guard rail", "Electrical Pole"]


def f2(tp, fp, fn):
    d = 5 * tp + 4 * fn + fp
    return 5 * tp / d if d else None


def invoke_ms(model: Path) -> float:
    import numpy as np
    from ai_edge_litert.interpreter import Interpreter

    interpreter = Interpreter(model_path=str(model), num_threads=4)
    interpreter.allocate_tensors()
    detail = interpreter.get_input_details()[0]
    data = np.random.default_rng(0).random(detail["shape"], dtype=np.float32)
    times = []
    for i in range(55):
        interpreter.set_tensor(detail["index"], data)
        start = time.perf_counter()
        interpreter.invoke()
        if i >= 5:
            times.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(times), 2)


def summarise(path: Path, model: Path) -> dict:
    report = json.loads(path.read_text(encoding="utf-8"))
    classes = report["classes"]
    rows, total = {}, [0, 0, 0]
    for name, c in classes.items():
        rec = c.get("recommended")
        if not rec:
            continue
        rows[name] = {"threshold": rec["threshold"], "recall": rec["recall"], "precision": rec["precision"],
                      "f2": rec["f2"], "fp": rec["fp"], "gt": c["gt"]}
        total = [total[0] + rec["tp"], total[1] + rec["fp"], total[2] + rec["fn"]]
    tp, fp, fn = total
    return {
        "images": report["images"],
        "model_sha256": report["model_sha256"],
        "invoke_ms_pc": invoke_ms(model),
        "all_classes": {"recall": round(tp / (tp + fn), 4), "precision": round(tp / (tp + fp), 4),
                        "f2": round(f2(tp, fp, fn), 4), "fp_per_image": round(fp / report["images"], 4),
                        "missed": fn, "gt": tp + fn},
        "classes": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("variants", nargs="+", help="name=thresholds.json:model.tflite")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {}
    for spec in args.variants:
        name, rest = spec.split("=", 1)
        thresholds, model = rest.split(":", 1) if rest.count(":") == 1 else rest.rsplit(":", 1)
        result[name] = summarise(ROOT / thresholds, ROOT / model)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    names = list(result)
    print(f"{'':22}" + "".join(f"{n:>22}" for n in names))
    print(f"{'invoke, ms (PC)':22}" + "".join(f"{result[n]['invoke_ms_pc']:>22}" for n in names))
    for key in ("recall", "precision", "f2", "fp_per_image"):
        print(f"{'all 21: ' + key:22}" + "".join(f"{result[n]['all_classes'][key]:>22}" for n in names))
    for cls in KEY:
        cells = []
        for n in names:
            r = result[n]["classes"].get(cls)
            cells.append(f"R{r['recall']:.3f} P{r['precision']:.3f} t{r['threshold']:.2f}" if r else "-")
        print(f"{cls:22}" + "".join(f"{c:>22}" for c in cells))


if __name__ == "__main__":
    main()
