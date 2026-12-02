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

Only image *names* are committed (tool/quality/manifest.txt); the images come
from the dataset (Kaggle "abtinzandi/obstacle-detection-dataset", ROD).
Needs numpy, Pillow and ai-edge-litert (or tflite-runtime).
"""
from __future__ import annotations

import argparse
import hashlib
import json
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


def decode(output, scale, pad_left, pad_top, width, height):
    """Mirror of YoloPostprocessor.decodeFromFloat32 (+ class-wise NMS)."""
    import numpy as np

    channels = 4 + len(CLASS_NAMES)
    tensor = output.reshape(-1)
    tensor = tensor.reshape(channels, -1) if output.shape[1] == channels else tensor.reshape(-1, channels).T
    multiplier = INPUT_SIZE if np.max(np.abs(tensor[:4, ::7])) <= 2.0 else 1.0
    scores = tensor[4:]
    best = np.argmax(scores, axis=0)
    confidence = scores[best, np.arange(scores.shape[1])]
    keep = np.flatnonzero(confidence > CONFIDENCE)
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


def evaluate(args) -> dict:
    import numpy as np
    from PIL import Image

    names = [n for n in (QUALITY / "manifest.txt").read_text().split() if n]
    interpreter = interpreter_for(args.model, args.threads)
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    channels_first = list(input_detail["shape"])[1] == 3
    tp = [0] * len(CLASS_NAMES)
    fp = [0] * len(CLASS_NAMES)
    gt_count = [0] * len(CLASS_NAMES)
    images = args.dataset / "test" / "images"
    labels = args.dataset / "test" / "labels"
    for index, name in enumerate(names):
        path = images / name
        with Image.open(path) as image:
            width, height = image.size
            tensor, scale, pad_left, pad_top = letterbox(image)
        if channels_first:
            tensor = tensor.transpose(2, 0, 1)
        interpreter.set_tensor(input_detail["index"], tensor[None].astype(np.float32))
        interpreter.invoke()
        predictions = decode(interpreter.get_tensor(output_detail["index"]), scale, pad_left, pad_top,
                             width, height)
        truth = ground_truth(labels / (Path(name).stem + ".txt"), width, height)
        for cls, _ in truth:
            gt_count[cls] += 1
        used = set()
        for _, cls, box in predictions:  # score-ordered one-to-one matching
            best, best_iou = None, MATCH_IOU
            for j, (gt_cls, gt_box) in enumerate(truth):
                if j in used or gt_cls != cls:
                    continue
                overlap = iou(box, gt_box)
                if overlap >= best_iou:
                    best, best_iou = j, overlap
            if best is None:
                fp[cls] += 1
            else:
                used.add(best)
                tp[cls] += 1
        if (index + 1) % 50 == 0:
            print(f"  {index + 1}/{len(names)} images", file=sys.stderr)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    classes = {
        CLASS_NAMES[c]: {"gt": gt_count[c], "tp": tp[c], "fp": fp[c],
                         "recall": ratio(tp[c], gt_count[c]), "precision": ratio(tp[c], tp[c] + fp[c])}
        for c in range(len(CLASS_NAMES)) if gt_count[c] or fp[c]
    }
    return {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "images": len(names),
        "settings": {"input": INPUT_SIZE, "confidence": CONFIDENCE, "nms_iou": NMS_IOU, "match_iou": MATCH_IOU},
        "overall": {"gt": sum(gt_count), "tp": sum(tp), "fp": sum(fp),
                    "recall": ratio(sum(tp), sum(gt_count)), "precision": ratio(sum(tp), sum(tp) + sum(fp))},
        "classes": classes,
    }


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
    args = parser.parse_args()

    if not (args.dataset / "test" / "images").is_dir():
        print(f"Dataset not found: {args.dataset}. Download it with kagglehub or pass --dataset.",
              file=sys.stderr)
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
