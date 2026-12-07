"""Model quality regression gate for the on-device YOLO (.tflite).

Evaluates the model on a fixed, labelled subset of the ROD test split with the
same geometry and thresholds as the app (lib/services/yolo_preprocessor.dart,
lib/services/yolo_postprocessor.dart) and compares recall/precision per class
with a committed baseline. Exit code 1 when recall regresses, so a retrained
model cannot silently get worse at finding people and obstacles.

    # check (CI or before replacing assets/models/yolo11n_rod.tflite)
    python tool/model_quality_gate.py
    # accept the current model as the new reference (review the diff!)
    python tool/model_quality_gate.py --update-baseline
    # recommend per-class warning thresholds by F2 (no gate, writes JSON)
    python tool/model_quality_gate.py --tune-thresholds --split valid

Only image *names* are committed (tool/quality/manifest.txt); the images come
from the dataset (Kaggle "abtinzandi/obstacle-detection-dataset", ROD).
Needs numpy, Pillow and ai-edge-litert (or tflite-runtime).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "tool" / "quality"
DEFAULT_DATASET = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
                   "/versions/4/ROD-Dataset/dataset")

# Must match lib/services/yolo_postprocessor.dart.
INPUT_SIZE = 320
CONFIDENCE = 0.25
NMS_IOU = 0.45
MAX_DETECTIONS = 40
MATCH_IOU = 0.5
CLASS_NAMES = ["Bike", "Building", "Car", "Person", "Stairs", "Traffic sign", "Electrical Pole", "Road",
               "Motorcycle", "Dustbin", "Dog", "Manhole", "Tree", "Guard rail", "Pedestrian crosswalk",
               "Truck", "Bus", "Bench", "Traffic Cone", "Fire hydrant", "Teraffic Barrel", "Plant Pot",
               "Electrical Box", "Chair", "Bicycle Rack"]

# Gate settings: a class is gated only with enough ground truth in the subset.
MIN_GT_FOR_CLASS_GATE = 20
OVERALL_RECALL_TOLERANCE = 0.02
CLASS_RECALL_TOLERANCE = 0.05
# Safety-critical classes get a tighter tolerance.
CRITICAL = {"Person": 0.03, "Car": 0.03, "Stairs": 0.03, "Electrical Pole": 0.03}

# Threshold tuning (--tune-thresholds). Warning thresholds live in
# SafetyService._rules; this sweep only recommends values, it never edits them.
SAFETY_RULES = ROOT / "lib" / "services" / "safety_service.dart"
SWEEP = tuple(round(0.10 + 0.05 * i, 2) for i in range(13))  # 0.10 .. 0.70
DEFAULT_THRESHOLDS_OUT = QUALITY / "thresholds.json"


def interpreter_for(model: Path, threads: int):
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        from tflite_runtime.interpreter import Interpreter  # type: ignore
    interpreter = Interpreter(model_path=str(model), num_threads=threads)
    interpreter.allocate_tensors()
    return interpreter


def letterbox(image):
    """Same geometry as the app: aspect-preserving resize, centred, pad 114."""
    import numpy as np
    from PIL import Image

    width, height = image.size
    scale = min(INPUT_SIZE / width, INPUT_SIZE / height)
    scaled_w = max(1, min(INPUT_SIZE, round(width * scale)))
    scaled_h = max(1, min(INPUT_SIZE, round(height * scale)))
    pad_left, pad_top = (INPUT_SIZE - scaled_w) // 2, (INPUT_SIZE - scaled_h) // 2
    canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, dtype=np.uint8)
    resized = image.convert("RGB").resize((scaled_w, scaled_h), Image.BILINEAR)
    canvas[pad_top:pad_top + scaled_h, pad_left:pad_left + scaled_w] = np.asarray(resized)
    return canvas.astype(np.float32) / 255.0, scale, pad_left, pad_top


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def decode(output, scale, pad_left, pad_top, width, height, confidence_floor=CONFIDENCE):
    """Mirror of YoloPostprocessor.decodeFromFloat32 (+ class-wise NMS).

    A lower ``confidence_floor`` keeps more candidates for threshold tuning.
    Greedy NMS only lets a higher score suppress a box, so the boxes at or
    above the app's 0.25 are exactly those the app would keep."""
    import numpy as np

    channels = 4 + len(CLASS_NAMES)
    tensor = output.reshape(-1)
    tensor = tensor.reshape(channels, -1) if output.shape[1] == channels else tensor.reshape(-1, channels).T
    multiplier = INPUT_SIZE if np.max(np.abs(tensor[:4, ::7])) <= 2.0 else 1.0
    scores = tensor[4:]
    best = np.argmax(scores, axis=0)
    confidence = scores[best, np.arange(scores.shape[1])]
    keep = np.flatnonzero(confidence > confidence_floor)
    candidates = []
    for i in keep:
        cx, cy, w, h = (float(v) * multiplier for v in tensor[:4, i])
        if w <= 0 or h <= 0:
            continue
        box = [min(max((cx - w / 2 - pad_left) / scale, 0), width),
               min(max((cy - h / 2 - pad_top) / scale, 0), height),
               min(max((cx + w / 2 - pad_left) / scale, 0), width),
               min(max((cy + h / 2 - pad_top) / scale, 0), height)]
        if box[2] - box[0] > 1 and box[3] - box[1] > 1:
            candidates.append((float(confidence[i]), int(best[i]), box))
    candidates.sort(key=lambda c: -c[0])
    result = []
    for candidate in candidates:
        if all(p[1] != candidate[1] or iou(p[2], candidate[2]) <= NMS_IOU for p in result):
            result.append(candidate)
            if len(result) == MAX_DETECTIONS:
                break
    return result


def ground_truth(label_file: Path, width, height):
    boxes = []
    if not label_file.is_file():
        return boxes
    for line in label_file.read_text().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        cls, coords = int(parts[0]), [float(v) for v in parts[1:]]
        if len(coords) == 4:
            cx, cy, w, h = coords
            xs, ys = [cx - w / 2, cx + w / 2], [cy - h / 2, cy + h / 2]
        else:  # polygon label: its axis-aligned envelope
            xs, ys = coords[0::2], coords[1::2]
        boxes.append((cls, [min(xs) * width, min(ys) * height, max(xs) * width, max(ys) * height]))
    return boxes


def match(predictions, truth):
    """Score-ordered one-to-one matching at IoU >= MATCH_IOU within a class.

    Returns ``(score, class, is_true_positive)`` in score order. Greedy in score
    order, so a prediction's outcome never depends on lower-scored ones: the
    result at a threshold t is this list filtered to score >= t."""
    used = set()
    result = []
    for score, cls, box in predictions:
        best, best_iou = None, MATCH_IOU
        for j, (gt_cls, gt_box) in enumerate(truth):
            if j in used or gt_cls != cls:
                continue
            overlap = iou(box, gt_box)
            if overlap >= best_iou:
                best, best_iou = j, overlap
        if best is not None:
            used.add(best)
        result.append((score, cls, best is not None))
    return result


def image_names(args) -> list[str]:
    if args.split == "test" and not args.all_images:
        return [n for n in (QUALITY / "manifest.txt").read_text().split() if n]
    return sorted(p.name for p in (args.dataset / args.split / "images").iterdir()
                  if p.suffix.lower() in {".jpg", ".jpeg", ".png"})


def run_model(args, confidence_floor=CONFIDENCE):
    """Yields (matched predictions, ground-truth classes) per image."""
    import numpy as np
    from PIL import Image

    names = image_names(args)
    interpreter = interpreter_for(args.model, args.threads)
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    channels_first = list(input_detail["shape"])[1] == 3
    images = args.dataset / args.split / "images"
    labels = args.dataset / args.split / "labels"
    for index, name in enumerate(names):
        with Image.open(images / name) as image:
            width, height = image.size
            tensor, scale, pad_left, pad_top = letterbox(image)
        if channels_first:
            tensor = tensor.transpose(2, 0, 1)
        interpreter.set_tensor(input_detail["index"], tensor[None].astype(np.float32))
        interpreter.invoke()
        predictions = decode(interpreter.get_tensor(output_detail["index"]), scale, pad_left, pad_top,
                             width, height, confidence_floor)
        truth = ground_truth(labels / (Path(name).stem + ".txt"), width, height)
        yield match(predictions, truth), [cls for cls, _ in truth]
        if (index + 1) % 50 == 0:
            print(f"  {index + 1}/{len(names)} images", file=sys.stderr)


def evaluate(args) -> dict:
    tp = [0] * len(CLASS_NAMES)
    fp = [0] * len(CLASS_NAMES)
    gt_count = [0] * len(CLASS_NAMES)
    images = 0
    for matched, truth in run_model(args):
        images += 1
        for cls in truth:
            gt_count[cls] += 1
        for _, cls, hit in matched:
            if hit:
                tp[cls] += 1
            else:
                fp[cls] += 1

    def ratio(a, b):
        return round(a / b, 4) if b else None

    classes = {
        CLASS_NAMES[c]: {"gt": gt_count[c], "tp": tp[c], "fp": fp[c],
                         "recall": ratio(tp[c], gt_count[c]), "precision": ratio(tp[c], tp[c] + fp[c])}
        for c in range(len(CLASS_NAMES)) if gt_count[c] or fp[c]
    }
    return {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "images": images,
        "settings": {"input": INPUT_SIZE, "confidence": CONFIDENCE, "nms_iou": NMS_IOU, "match_iou": MATCH_IOU},
        "overall": {"gt": sum(gt_count), "tp": sum(tp), "fp": sum(fp),
                    "recall": ratio(sum(tp), sum(gt_count)), "precision": ratio(sum(tp), sum(tp) + sum(fp))},
        "classes": classes,
    }


# ---------------------------------------------------------------- threshold tuning

def f2(tp: int, fp: int, fn: int) -> float | None:
    """F-beta with beta=2: recall counts four times as much as precision."""
    denominator = 5 * tp + 4 * fn + fp
    return 5 * tp / denominator if denominator else None


def metrics_at(scored, gt: int, threshold: float) -> dict:
    """``scored``: (score, is_true_positive) of one class over all images."""
    tp = sum(1 for score, hit in scored if score >= threshold and hit)
    fp = sum(1 for score, hit in scored if score >= threshold and not hit)
    fn = gt - tp

    def ratio(a, b):
        return round(a / b, 4) if b else None

    value = f2(tp, fp, fn)
    return {"threshold": threshold, "tp": tp, "fp": fp, "fn": fn, "recall": ratio(tp, gt),
            "precision": ratio(tp, tp + fp), "f2": None if value is None else round(value, 4)}


def recommend(curve: list[dict], min_precision: float = 0.0) -> dict | None:
    """Highest F2; a tie goes to the higher threshold (fewer false alarms)."""
    eligible = [row for row in curve if row["f2"] is not None
                and (row["precision"] or 0.0) >= min_precision]
    return max(eligible, key=lambda row: (row["f2"], row["threshold"]), default=None)


def app_thresholds(source: Path = SAFETY_RULES) -> dict[str, float]:
    """Warning thresholds the app uses now, read from SafetyService._rules,
    keyed by the model's class name. Context classes (road, building, signs,
    crosswalk) have no rule and are not tuned."""
    return parse_app_thresholds(source.read_text(encoding="utf-8"))


def parse_app_thresholds(text: str) -> dict[str, float]:
    """app_thresholds() for the text of a safety_service.dart (e.g. from git)."""
    default = re.search(r"const _Rule\([^)]*this\.confidence = ([0-9.]+)", text)
    if default is None:
        raise ValueError("no SafetyService._rules in this text")
    default = float(default.group(1))
    by_lower = {name.lower(): name for name in CLASS_NAMES}
    by_lower["traffic barrel"] = by_lower.pop("teraffic barrel")
    result = {}
    for key, value in re.findall(r"'([a-z ]+)': _Rule\('[^']*', \d(?:, ([0-9.]+))?\)", text):
        result[by_lower[key]] = float(value) if value else default
    return result


def tune_report(per_class: dict, gt_count: dict, rules: dict[str, float],
                thresholds=SWEEP, min_precision: float = 0.0) -> dict:
    """``per_class``: class name -> [(score, is_true_positive)]."""
    classes = {}
    for name, current in rules.items():
        scored, gt = per_class.get(name, []), gt_count.get(name, 0)
        curve = [metrics_at(scored, gt, t) for t in thresholds]
        best = recommend(curve, min_precision)
        classes[name] = {
            "gt": gt,
            "low_support": gt < MIN_GT_FOR_CLASS_GATE,
            "current": metrics_at(scored, gt, current),
            "recommended": best,
            # The app drops boxes below CONFIDENCE before SafetyService sees them.
            "needs_lower_decode_threshold": best is not None and best["threshold"] < CONFIDENCE,
            "curve": curve,
        }
    return classes


def tune(args) -> dict:
    rules = app_thresholds()
    floor = min(SWEEP)
    per_class = {name: [] for name in CLASS_NAMES}
    gt_count = {name: 0 for name in CLASS_NAMES}
    images = 0
    for matched, truth in run_model(args, confidence_floor=floor - 1e-6):
        images += 1
        for cls in truth:
            gt_count[CLASS_NAMES[cls]] += 1
        for score, cls, hit in matched:
            per_class[CLASS_NAMES[cls]].append((score, hit))
    return {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "split": args.split,
        "images": images,
        "subset": "manifest" if args.split == "test" and not args.all_images else "all",
        "app_decode_threshold": CONFIDENCE,
        "min_precision": args.min_precision,
        "note": ("Single-image metrics. The app also needs 2 of 3 frames to confirm a warning, "
                 "which removes many one-frame false positives, so precision on the street is "
                 "higher than here. Tune on 'valid', confirm on 'test'; never change "
                 "SafetyService._rules from a low_support class alone."),
        "classes": tune_report(per_class, gt_count, rules, SWEEP, args.min_precision),
    }


def print_tuning(report: dict) -> None:
    def cell(row):
        if not row:
            return f"{'-':>27}"
        def pct(v):
            return "  - " if v is None else f"{v:4.2f}"
        return f"{row['threshold']:5.2f}  R={pct(row['recall'])} P={pct(row['precision'])} F2={pct(row['f2'])}"

    print(f"{report['split']}: {report['images']} images ({report['subset']}), "
          f"min precision {report['min_precision']}")
    print(f"{'class':16} {'gt':>4}   {'now':27}   {'F2-best':27}  flags")
    for name, entry in sorted(report["classes"].items(), key=lambda item: -item[1]["gt"]):
        flags = []
        if entry["low_support"]:
            flags.append("low support")
        if entry["needs_lower_decode_threshold"]:
            flags.append(f"needs decode < {report['app_decode_threshold']}")
        print(f"{name:16} {entry['gt']:4}   {cell(entry['current'])}   {cell(entry['recommended'])}  "
              f"{', '.join(flags)}")
    print(report["note"])


def compare(current: dict, baseline: dict) -> list[str]:
    failures = []
    drop = baseline["overall"]["recall"] - current["overall"]["recall"]
    if drop > OVERALL_RECALL_TOLERANCE:
        failures.append(f"overall recall {baseline['overall']['recall']:.3f} -> "
                        f"{current['overall']['recall']:.3f} (-{drop:.3f})")
    for name, reference in baseline["classes"].items():
        if reference["gt"] < MIN_GT_FOR_CLASS_GATE or reference["recall"] is None:
            continue
        now = current["classes"].get(name, {}).get("recall") or 0.0
        tolerance = CRITICAL.get(name, CLASS_RECALL_TOLERANCE)
        if reference["recall"] - now > tolerance:
            failures.append(f"{name}: recall {reference['recall']:.3f} -> {now:.3f} "
                            f"(allowed -{tolerance:.2f})")
    return failures


def make_manifest(dataset: Path, count: int) -> None:
    """Deterministic subset: every k-th test image by name (run once)."""
    images = sorted(p.name for p in (dataset / "test" / "images").iterdir()
                    if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    step = max(1, len(images) // count)
    QUALITY.mkdir(parents=True, exist_ok=True)
    (QUALITY / "manifest.txt").write_text("\n".join(images[::step][:count]) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--baseline", type=Path, default=QUALITY / "baseline.json")
    parser.add_argument("--report", type=Path, help="write the full current metrics here")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--make-manifest", type=int, metavar="N", help="(re)create the N-image subset list")
    parser.add_argument("--tune-thresholds", action="store_true",
                        help="recommend per-class warning thresholds by F2 instead of gating")
    parser.add_argument("--split", default="test", help="dataset split folder (tune on 'valid')")
    parser.add_argument("--all-images", action="store_true",
                        help="every image of the split, not the 300-image manifest")
    parser.add_argument("--min-precision", type=float, default=0.0,
                        help="with --tune-thresholds: ignore thresholds below this precision")
    parser.add_argument("--thresholds-out", type=Path, default=DEFAULT_THRESHOLDS_OUT)
    args = parser.parse_args()

    if not (args.dataset / args.split / "images").is_dir():
        print(f"Dataset not found: {args.dataset / args.split}. Download it with kagglehub or pass --dataset.",
              file=sys.stderr)
        return 2
    if args.tune_thresholds:
        report = tune(args)
        args.thresholds_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print_tuning(report)
        print(f"Written: {args.thresholds_out}")
        return 0
    if args.split != "test" or args.all_images:
        print("The recall gate compares the fixed test manifest only; use --tune-thresholds "
              "for other splits.", file=sys.stderr)
        return 2
    if args.make_manifest:
        make_manifest(args.dataset, args.make_manifest)
    current = evaluate(args)
    text = json.dumps(current, indent=2, ensure_ascii=False) + "\n"
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    overall = current["overall"]
    print(f"overall: recall={overall['recall']} precision={overall['precision']} "
          f"(gt={overall['gt']}, images={current['images']})")
    if args.update_baseline:
        args.baseline.write_text(text, encoding="utf-8")
        print(f"Baseline written: {args.baseline}")
        return 0
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    failures = compare(current, baseline)
    if failures:
        print("MODEL QUALITY REGRESSION:", *failures, sep="\n  ")
        return 1
    same = current["model_sha256"] == baseline["model_sha256"]
    print("OK: no recall regression" + ("" if same else " (new model; consider --update-baseline)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
