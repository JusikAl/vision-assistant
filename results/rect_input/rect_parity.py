"""Square vs rectangular model input on the same portrait frames.

The phone's frame is portrait (720x1280). Letterboxed into 416x416 it fills
234x416; a model exported with a 256 wide x 416 high input sees the same
pixels at the same scale with 11 px of padding instead of 91. This script
checks that the two inputs give the same warnings.

The ROD validation images (never test) are square, so each one is cut to a
centred 9:16 portrait crop. Both models of a pair get the crop through the
app's own code: NV21 packing, the Dart preprocessor and the Dart decoder
(build/yolo_bridge.exe), with the app's warning thresholds
(assets/config/safety_thresholds.json). Reported per pair:

  agreement  warnings of one model matched by the other (same class,
             IoU >= 0.5), box IoU and confidence difference of the matches
  accuracy   recall / precision / F2 of each model against the labels of the
             warning classes in the crop (a label is kept when at least half
             of its box is inside), at the app's thresholds and at each
             model's own thresholds (INT8 models output confidence on a
             coarse grid of about ten levels that differs between exports,
             so one threshold lands on different levels), with a bootstrap
             95 % interval of the difference

    .venv\\Scripts\\python.exe results/rect_input/rect_parity.py --out results/rect_input/parity.json
        --pairs fp32_square_vs_rect int8_square_vs_rect int8_square_vs_rect_portrait_calibration
                reference_square_fp32_vs_int8
    .venv\\Scripts\\python.exe results/rect_input/rect_parity.py --out results/rect_input/parity_288.json
        --pairs fp32_square_vs_rect288 int8_square_vs_rect288
    # per-class intervals (added later; the earlier files lack them)
    .venv\\Scripts\\python.exe results/rect_input/rect_parity.py --out results/rect_input/parity_288_classes.json
        --pairs int8_square_vs_rect288
"""
import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))

import evaluate_person  # noqa: E402
import model_quality_gate as gate  # noqa: E402

VARIANTS = ROOT / "build" / "model_variants"
# (first, second): square vs rectangular input; the last pair is the scale
# of ordinary INT8 rounding noise between the two square exports.
PAIRS = {
    "fp32_square_vs_rect": (VARIANTS / "rod_e416.tflite", VARIANTS / "rod_r416x256.tflite"),
    "int8_square_vs_rect": (VARIANTS / "rod_e416q.tflite", VARIANTS / "rod_r416x256q.tflite"),
    # The same export calibrated on portrait crops (make_portrait_calibration.py).
    "int8_square_vs_rect_portrait_calibration": (VARIANTS / "rod_e416q.tflite", VARIANTS / "rod_r416x256qp.tflite"),
    "reference_square_fp32_vs_int8": (VARIANTS / "rod_e416.tflite", VARIANTS / "rod_e416q.tflite"),
    # 288 wide: 27 px grey bands at each side of the frame instead of 11.
    "fp32_square_vs_rect288": (VARIANTS / "rod_e416.tflite", VARIANTS / "rod_r416x288.tflite"),
    "int8_square_vs_rect288": (VARIANTS / "rod_e416q.tflite", VARIANTS / "rod_r416x288q.tflite"),
}
SIDES = ("first", "second")
FOCUS = ("Person", "Car", "Stairs", "Bus", "Guard rail", "Tree", "Electrical Pole", "Bike")


# The same crop as model_quality_gate.py --portrait (it moved there).
portrait_crop = gate.portrait_crop

class Model:
    def __init__(self, path: Path, threads: int):
        from ai_edge_litert.interpreter import Interpreter

        self.path = path
        self.sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        self.interpreter = Interpreter(model_path=str(path), num_threads=threads)
        self.interpreter.allocate_tensors()
        self.input = self.interpreter.get_input_details()[0]
        self.output = self.interpreter.get_output_details()[0]
        shape = [int(v) for v in self.input["shape"]]
        self.nhwc = shape[3] == 3
        self.height, self.width = (shape[1], shape[2]) if self.nhwc else (shape[2], shape[3])
        self.output_shape = [int(v) for v in self.output["shape"]]
        self.invoke_ms = []

    def detections(self, bridge, raw: Path, tensor_file: Path, out_file: Path, frame):
        import numpy as np

        width, height, stride = frame
        bridge.call(op="prepare", input=str(raw), output=str(tensor_file), width=width, height=height,
                    stride=stride, nhwc=self.nhwc, input_width=self.width, input_height=self.height)
        shape = (self.height, self.width, 3) if self.nhwc else (3, self.height, self.width)
        tensor = np.fromfile(tensor_file, dtype=np.float32).reshape(shape)[None]
        self.interpreter.set_tensor(self.input["index"], tensor)
        start = time.perf_counter()
        self.interpreter.invoke()
        self.invoke_ms.append((time.perf_counter() - start) * 1000)
        self.interpreter.get_tensor(self.output["index"]).astype(np.float32).tofile(out_file)
        return bridge.call(op="decode", input=str(out_file), shape=self.output_shape)["detections"]


def warnings(detections, thresholds):
    """(score, class id, box) of the detections at the app's warning thresholds."""
    result = []
    for d in detections:
        threshold = thresholds.get(d["class_name"])
        if threshold is not None and d["confidence"] >= threshold:
            result.append((d["confidence"], gate.CLASS_NAMES.index(d["class_name"]), d["bbox"]))
    return sorted(result, key=lambda w: -w[0])


def pair_up(first, second):
    """Greedy same-class matching at IoU >= 0.5: (matches, only first, only second)."""
    used, matches, only_first = set(), [], 0
    for score, cls, box in first:
        best, best_iou = None, 0.5
        for j, (other_score, other_cls, other_box) in enumerate(second):
            if j in used or other_cls != cls:
                continue
            overlap = gate.iou(box, other_box)
            if overlap >= best_iou:
                best, best_iou = j, overlap
        if best is None:
            only_first += 1
        else:
            used.add(best)
            matches.append((best_iou, second[best][0] - score, cls))
    return matches, only_first, len(second) - len(used)


def totals(images, model_key, thresholds):
    """Per-image (tp, fp, fn) of one model over the warning classes at
    ``thresholds`` (class name -> threshold)."""
    import numpy as np

    rows = []
    for image in images:
        tp = fp = 0
        for name, score, hit in image["scored"][model_key]:
            if score >= thresholds[name]:
                tp += hit
                fp += not hit
        rows.append((tp, fp, sum(image["gt"].values()) - tp))
    return np.array(rows, dtype=np.int64).reshape(-1, 3)


def summary(rows):
    tp, fp, fn = (int(v) for v in rows.sum(axis=0))
    value = gate.f2(tp, fp, fn)
    return {"tp": tp, "fp": fp, "fn": fn,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "f2": None if value is None else round(value, 4)}


def bootstrap_difference(first, second, rounds=2000, seed=0):
    """95 % interval of (second - first) F2 and recall, images resampled."""
    import numpy as np

    rng = np.random.default_rng(seed)
    f2_diff, recall_diff = [], []
    for _ in range(rounds):
        pick = rng.integers(0, len(first), len(first))
        a, b = first[pick].sum(axis=0), second[pick].sum(axis=0)
        f2_diff.append(gate.f2(*b) - gate.f2(*a))
        recall_diff.append(b[0] / (b[0] + b[2]) - a[0] / (a[0] + a[2]))
    point = (gate.f2(*second.sum(axis=0)) - gate.f2(*first.sum(axis=0)),
             second[:, 0].sum() / (second[:, 0].sum() + second[:, 2].sum())
             - first[:, 0].sum() / (first[:, 0].sum() + first[:, 2].sum()))

    def interval(values):
        return [round(float(np.percentile(values, 2.5)), 4), round(float(np.percentile(values, 97.5)), 4)]

    return {"f2": round(float(point[0]), 4), "f2_95ci": interval(f2_diff),
            "recall": round(float(point[1]), 4), "recall_95ci": interval(recall_diff)}


def class_totals(images, model_key, thresholds, key):
    """Per-image (tp, fp, fn) of one class (rule key) at its threshold."""
    import numpy as np

    rows = []
    for image in images:
        tp = fp = 0
        for name, score, hit in image["scored"][model_key]:
            if name == key and score >= thresholds[key]:
                tp += hit
                fp += not hit
        rows.append((tp, fp, image["gt"].get(key, 0) - tp))
    return np.array(rows, dtype=np.int64).reshape(-1, 3)


def class_difference(first, second, rounds=2000, seed=0):
    """One class, second minus first, paired over images: recall change with
    a bootstrap 95 % interval, labels found by only one model (net per
    image) and the change in false positives."""
    import numpy as np

    rng = np.random.default_rng(seed)
    labels = first[:, 0] + first[:, 2]
    total = int(labels.sum())
    diffs = []
    for _ in range(rounds):
        pick = rng.integers(0, len(first), len(first))
        found = labels[pick].sum()
        if found:
            diffs.append((second[pick, 0].sum() - first[pick, 0].sum()) / found)
    return {"labels": total,
            "recall": round(float((second[:, 0].sum() - first[:, 0].sum()) / total), 4) if total else None,
            "recall_95ci": ([round(float(np.percentile(diffs, 2.5)), 4), round(float(np.percentile(diffs, 97.5)), 4)]
                            if diffs else None),
            "found_only_by_first": int(np.maximum(first[:, 0] - second[:, 0], 0).sum()),
            "found_only_by_second": int(np.maximum(second[:, 0] - first[:, 0], 0).sum()),
            "false_positives": int(second[:, 1].sum() - first[:, 1].sum())}


def class_rows(images, model_key, thresholds):
    """Per focus class: labels and metrics at ``thresholds``."""
    result = {}
    for name in FOCUS:
        key = name.lower()
        gt = sum(image["gt"].get(key, 0) for image in images)
        scored = [(score, hit) for image in images for n, score, hit in image["scored"][model_key] if n == key]
        row = gate.metrics_at(scored, gt, thresholds[key])
        result[name] = {k: row[k] for k in ("threshold", "tp", "fp", "fn", "recall", "precision", "f2")}
        result[name]["labels"] = gt
    return result


def own_thresholds(images, model_key, rules):
    """The app's selection rule on this model's own outputs: per class the
    highest F2 over the sweep grid, ties to the lower threshold (what
    tool/select_thresholds.py does on the square validation images)."""
    per_class = {name: [] for name in rules}
    gt_count = {name: 0 for name in rules}
    for image in images:
        for name, count in image["gt"].items():
            gt_count[name] += count
        for name, score, hit in image["scored"][model_key]:
            per_class[name].append((score, hit))
    report = gate.tune_report(per_class, gt_count, rules)
    return {name: (row["recommended"]["threshold"] if row["recommended"] else rules[name])
            for name, row in report.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--limit", type=int, help="first N validation images (default: all)")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--pairs", nargs="+", choices=sorted(PAIRS), default=sorted(PAIRS))
    parser.add_argument("--scratch", type=Path, default=ROOT / "build" / "bridge_scratch" / "rect_parity",
                        help="folder of the bridge's frame and tensor files; one per concurrent run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    # Warning classes and their thresholds, keyed by the model's class name.
    app_rules = gate.app_thresholds()
    rule_key = {name: name.lower() for name in app_rules}
    rules = {name.lower(): value for name, value in app_rules.items()}
    images_dir = args.dataset / "valid" / "images"
    labels_dir = args.dataset / "valid" / "labels"
    names = sorted(p.name for p in images_dir.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    if args.limit:
        names = names[: args.limit]
    loaded = {}

    def model(path):
        if path not in loaded:
            loaded[path] = Model(path, args.threads)
        return loaded[path]

    models = {key: (model(first), model(second)) for key, (first, second) in PAIRS.items() if key in args.pairs}

    scratch = args.scratch
    scratch.mkdir(parents=True, exist_ok=True)
    raw, tensor_file, out_file = scratch / "frame.nv21", scratch / "input.f32", scratch / "output.f32"
    bridge = evaluate_person.DartBridge(gate.DART_BRIDGE)

    from PIL import Image

    # Per image: labels of the warning classes, and per model every
    # warning-class detection the decoder kept (confidence >= the app's decode
    # floor) as (class, score, matched a label).
    images = []
    agreement = {key: {"matches": [], "only_first": 0, "only_second": 0} for key in models}
    started = time.time()
    try:
        for index, name in enumerate(names):
            with Image.open(images_dir / name) as image:
                rgb = image.convert("RGB")
                truth = gate.ground_truth(labels_dir / (Path(name).stem + ".txt"), *rgb.size)
                crop, kept = portrait_crop(rgb, truth)
            kept = [(cls, box) for cls, box in kept if gate.CLASS_NAMES[cls] in app_rules]
            packed, stride = evaluate_person.nv21(crop)
            raw.write_bytes(packed)
            frame = (crop.width, crop.height, int(stride))
            record = {"gt": {}, "scored": {}}
            for cls, _ in kept:
                key = rule_key[gate.CLASS_NAMES[cls]]
                record["gt"][key] = record["gt"].get(key, 0) + 1
            at_app = {}
            # Each model runs once per frame, even when it is in two pairs.
            for path, m in loaded.items():
                detections = m.detections(bridge, raw, tensor_file, out_file, frame)
                candidates = warnings(detections, {n: 0.0 for n in app_rules})
                record["scored"][str(path)] = [(rule_key[gate.CLASS_NAMES[cls]], score, hit)
                                               for score, cls, hit in gate.match(candidates, kept)]
                at_app[path] = warnings(detections, app_rules)
            images.append(record)
            for key, (first, second) in models.items():
                matches, only_first, only_second = pair_up(at_app[first.path], at_app[second.path])
                agreement[key]["matches"].extend(matches)
                agreement[key]["only_first"] += only_first
                agreement[key]["only_second"] += only_second
            if (index + 1) % 250 == 0:
                print(f"{index + 1}/{len(names)} images, {time.time() - started:.0f} s", flush=True)
    finally:
        bridge.close()

    own = {path: own_thresholds(images, str(path), rules) for path in loaded}
    report = {
        "images": len(names), "split": "valid", "crop": "centred 9:16 portrait",
        "labels": "warning classes only (classes with a threshold in assets/config/safety_thresholds.json)",
        "app_thresholds": "assets/config/safety_thresholds.json, chosen for the square 416 INT8 model",
        "own_thresholds": ("per model: the app's selection rule (highest F2 on the sweep grid, ties lower) "
                           "run on these portrait crops; chosen and scored on the same images, so optimistic "
                           "for every model alike"),
        "models": {str(path.relative_to(ROOT)).replace("\\", "/"): {
            "sha256": m.sha256, "input": f"{m.width}x{m.height}",
            "invoke_ms_p50_during_run": round(statistics.median(m.invoke_ms), 2),
            "own_thresholds": own[path]} for path, m in loaded.items()},
        "pairs": {},
    }
    for key, (first, second) in models.items():
        a = agreement[key]
        ious = [m[0] for m in a["matches"]]
        shifts = [m[1] for m in a["matches"]]
        deltas = [abs(v) for v in shifts]
        total = {"first": len(a["matches"]) + a["only_first"], "second": len(a["matches"]) + a["only_second"]}
        accuracy = {}
        for label, rule_of in (("at_app_thresholds", lambda m: rules), ("at_own_thresholds", lambda m: own[m.path])):
            rows = {side: totals(images, str(m.path), rule_of(m)) for side, m in zip(SIDES, (first, second))}
            accuracy[label] = {
                **{side: summary(rows[side]) for side in SIDES},
                "second_minus_first": bootstrap_difference(rows["first"], rows["second"]),
                "per_class": {side: class_rows(images, str(m.path), rule_of(m))
                              for side, m in zip(SIDES, (first, second))},
                # Paired over the same images: is a class's change more than noise?
                "per_class_second_minus_first": {
                    name: class_difference(class_totals(images, str(first.path), rule_of(first), name.lower()),
                                               class_totals(images, str(second.path), rule_of(second), name.lower()))
                    for name in FOCUS},
            }
        report["pairs"][key] = {
            "first": str(first.path.relative_to(ROOT)).replace("\\", "/"),
            "second": str(second.path.relative_to(ROOT)).replace("\\", "/"),
            "agreement_at_app_thresholds": {
                "warnings_first": total["first"], "warnings_second": total["second"],
                "matched": len(a["matches"]), "only_first": a["only_first"], "only_second": a["only_second"],
                "share_of_first_matched": round(len(a["matches"]) / total["first"], 4) if total["first"] else None,
                "share_of_second_matched": round(len(a["matches"]) / total["second"], 4) if total["second"] else None,
                "box_iou_median": round(statistics.median(ious), 4) if ious else None,
                "box_iou_p5": round(sorted(ious)[int(0.05 * (len(ious) - 1))], 4) if ious else None,
                "confidence_diff_median": round(statistics.median(deltas), 4) if deltas else None,
                "confidence_diff_p95": round(sorted(deltas)[int(0.95 * (len(deltas) - 1))], 4) if deltas else None,
                # second minus first: a shift moves every warning threshold.
                "confidence_shift_median": round(statistics.median(shifts), 4) if shifts else None,
            },
            "accuracy": accuracy,
        }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
