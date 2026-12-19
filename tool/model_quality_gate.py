"""Model quality regression gate for the on-device YOLO (.tflite).

Evaluates the model on a fixed, labelled subset of the ROD test split with the
same geometry and thresholds as the app (lib/services/yolo_preprocessor.dart,
lib/services/yolo_postprocessor.dart) and compares recall/precision per class
with a committed baseline. Exit code 1 when recall regresses, so a retrained
model cannot silently get worse at finding people and obstacles.

    # check (CI or before replacing assets/models/yolo11n_rod.tflite); the
    # shipped model has a 288x416 input, so it is gated on portrait crops
    python tool/model_quality_gate.py --portrait
    # accept the current model as the new reference (review the diff!)
    python tool/model_quality_gate.py --portrait --update-baseline
    # recommend per-class warning thresholds by F2 on validation (writes JSON;
    # tool/select_thresholds.py then writes them into the shared config)
    python tool/model_quality_gate.py --tune-thresholds --split valid --all-images
    # mAP50 / mAP50-95 (low floor, as in YOLO val)
    python tool/model_quality_gate.py --map --split valid --all-images

Decode settings and the per-class warning thresholds come from
assets/config/safety_thresholds.json (tool/safety_config.py), the file the app
reads, so the scripts and the phone cannot drift apart. The gate counts a box
as a prediction only at the app's own threshold for its class.

Preprocessing (--pipeline): "dart" runs the app's own NV21 preprocessor
(tool/tz13_yolo_bridge.dart compiled to build/yolo_bridge.exe:
`dart compile exe tool/tz13_yolo_bridge.dart -o build/yolo_bridge.exe`);
"python" is the RGB letterbox() mirror, which differs from the app by up to
0.27 in confidence (tool/parity_images.py). Tuning, mAP and the tables use
"dart" by default; the recall gate keeps "python" to stay comparable with its
baseline.

The test split is for one final run after the thresholds are fixed and the
test is cleaned (tool/dedup_phash.py writes tool/quality/test_clean.txt).
Tables III (person, every threshold) and IV (per class at the app's
thresholds, plus "all 21 classes") and mAP come from that single run:
    python tool/model_quality_gate.py --tables tool/quality/test_final --split test --all-images \
        --image-list tool/quality/test_clean.txt

A rectangular (portrait) input, e.g. 288x416, sees a square photo between
wide grey bands; the phone gives it a portrait frame. --portrait evaluates a
centred 9:16 crop of each photo instead (labels at least half inside), for
every mode; the recall gate then compares with tool/quality/baseline_portrait.json:
    python tool/model_quality_gate.py --portrait --model build/model_variants/rod_r416x288q.tflite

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import safety_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "tool" / "quality"
DEFAULT_DATASET = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
                   "/versions/4/ROD-Dataset/dataset")

# The app's decoder settings, from the shared config (YoloPostprocessor checks
# the same file in test/safety_config_test.dart).
CONFIG = safety_config.load_config()
# Set from the model's input tensor by interpreter_for(): width and height
# (288x416 for a portrait export) and the longer side.
INPUT_WIDTH = INPUT_HEIGHT = INPUT_SIZE = 320
# --portrait: the phone's frame is portrait (720x1280), the ROD photos are
# square. Each photo is cut to this centred width:height crop.
PORTRAIT = (9, 16)
CONFIDENCE = safety_config.decode_threshold(CONFIG)
NMS_IOU = CONFIG["decode"]["nms_iou"]
MAX_DETECTIONS = CONFIG["decode"]["max_detections"]
CONTEXT_MIN_CONFIDENCE = CONFIG["context_min_confidence"]
MATCH_IOU = 0.5
CLASS_NAMES = safety_config.CLASS_NAMES
# mAP follows the usual YOLO validation protocol on the app's letterbox:
# a very low floor, NMS IoU 0.7, up to 300 boxes, IoU 0.50:0.95.
MAP_CONFIDENCE = 0.001
MAP_NMS_IOU = 0.7
MAP_MAX_DETECTIONS = 300
MAP_IOUS = tuple(round(0.5 + 0.05 * i, 2) for i in range(10))

# Gate settings: a class is gated only with enough ground truth in the subset.
MIN_GT_FOR_CLASS_GATE = 20
OVERALL_RECALL_TOLERANCE = 0.02
CLASS_RECALL_TOLERANCE = 0.05
# Safety-critical classes get a tighter tolerance.
CRITICAL = {"Person": 0.03, "Car": 0.03, "Stairs": 0.03, "Electrical Pole": 0.03}

# Threshold tuning (--tune-thresholds). Warning thresholds live in the shared
# config; this sweep only recommends values (tool/select_thresholds.py writes
# them). Older commits kept them in SafetyService._rules (parse_app_thresholds).
SAFETY_RULES = ROOT / "lib" / "services" / "safety_service.dart"
_GRID = CONFIG["selection"]["grid"]
SWEEP = tuple(round(_GRID[0] + _GRID[2] * i, 2)
              for i in range(round((_GRID[1] - _GRID[0]) / _GRID[2]) + 1))  # 0.10 .. 0.70
TIE = CONFIG["selection"]["tie"]
DEFAULT_THRESHOLDS_OUT = QUALITY / "thresholds.json"


def interpreter_for(model: Path, threads: int):
    """The model's interpreter; also sets INPUT_WIDTH/INPUT_HEIGHT (and
    INPUT_SIZE, the longer side) from its input tensor, so letterbox(),
    decode() and the Dart bridge use the model's own size."""
    global INPUT_SIZE, INPUT_WIDTH, INPUT_HEIGHT
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        from tflite_runtime.interpreter import Interpreter  # type: ignore
    interpreter = Interpreter(model_path=str(model), num_threads=threads)
    interpreter.allocate_tensors()
    shape = [int(v) for v in interpreter.get_input_details()[0]["shape"]]
    channels_first = len(shape) == 4 and shape[1] == 3
    height, width = (shape[2], shape[3]) if channels_first else (shape[1], shape[2])
    channels = shape[1] if channels_first else shape[-1]
    if len(shape) != 4 or shape[0] != 1 or channels != 3 or width % 32 or height % 32:
        raise SystemExit(f"{model}: unsupported input shape {shape}")
    # A rectangular (portrait) input sees a square photo with wide grey bands;
    # evaluate it with --portrait, as the phone feeds it.
    INPUT_WIDTH, INPUT_HEIGHT = width, height
    INPUT_SIZE = max(width, height)
    return interpreter


def input_label():
    """The input size for reports: 416 for a square input, "288x416" else."""
    return INPUT_SIZE if INPUT_WIDTH == INPUT_HEIGHT else f"{INPUT_WIDTH}x{INPUT_HEIGHT}"


def anchors_for(width: int, height: int) -> int:
    """Output anchors of a YOLO input (strides 8, 16, 32)."""
    return sum((width // stride) * (height // stride) for stride in (8, 16, 32))


def input_for_anchors(anchors: int) -> tuple[int, int]:
    """(width, height) of the input behind a YOLO output with this many
    anchors. The loaded model's own input when its count matches: a
    rectangular input cannot be told from its anchors (288x416 and 416x288
    both give 2457). Otherwise the square side, so a stale INPUT_* from
    another model does not matter."""
    if anchors_for(INPUT_WIDTH, INPUT_HEIGHT) == anchors:
        return INPUT_WIDTH, INPUT_HEIGHT
    side = side_for_anchors(anchors)
    return side, side


def side_for_anchors(anchors: int) -> int:
    """Input side of a YOLO output with this many anchors (strides 8, 16, 32):
    anchors = 21 * (side / 32)^2, so 2100 -> 320, 3549 -> 416. decode() takes
    the side from the output itself, not from INPUT_SIZE, which the last
    loaded model sets."""
    side = round(32 * (anchors / 21) ** 0.5)
    if side % 32 or 21 * (side // 32) ** 2 != anchors:
        raise ValueError(f"{anchors} anchors is not a square YOLO input")
    return side


def letterbox(image):
    """Same geometry as the app: aspect-preserving resize, centred, pad 114."""
    import numpy as np
    from PIL import Image

    width, height = image.size
    scale = min(INPUT_WIDTH / width, INPUT_HEIGHT / height)
    scaled_w = max(1, min(INPUT_WIDTH, round(width * scale)))
    scaled_h = max(1, min(INPUT_HEIGHT, round(height * scale)))
    pad_left, pad_top = (INPUT_WIDTH - scaled_w) // 2, (INPUT_HEIGHT - scaled_h) // 2
    canvas = np.full((INPUT_HEIGHT, INPUT_WIDTH, 3), 114, dtype=np.uint8)
    resized = image.convert("RGB").resize((scaled_w, scaled_h), Image.BILINEAR)
    canvas[pad_top:pad_top + scaled_h, pad_left:pad_left + scaled_w] = np.asarray(resized)
    return canvas.astype(np.float32) / 255.0, scale, pad_left, pad_top


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def decode(output, scale, pad_left, pad_top, width, height, confidence_floor=CONFIDENCE,
           nms_iou=NMS_IOU, max_detections=MAX_DETECTIONS):
    """Mirror of YoloPostprocessor.decodeFromFloat32 (+ class-wise NMS).

    A lower ``confidence_floor`` keeps more candidates for threshold tuning.
    Greedy NMS only lets a higher score suppress a box, so the boxes at or
    above the app's decode floor are exactly those the app would keep."""
    import numpy as np

    channels = 4 + len(CLASS_NAMES)
    tensor = output.reshape(-1)
    tensor = tensor.reshape(channels, -1) if output.shape[1] == channels else tensor.reshape(-1, channels).T
    # Normalized boxes: x and w scale by the input width, y and h by its height.
    scale_x, scale_y = (input_for_anchors(tensor.shape[1]) if np.max(np.abs(tensor[:4, ::7])) <= 2.0
                        else (1.0, 1.0))
    scores = tensor[4:]
    best = np.argmax(scores, axis=0)
    confidence = scores[best, np.arange(scores.shape[1])]
    keep = np.flatnonzero(confidence > confidence_floor)
    candidates = []
    for i in keep:
        cx, cy, w, h = (float(v) * m for v, m in zip(tensor[:4, i], (scale_x, scale_y, scale_x, scale_y)))
        if w <= 0 or h <= 0:
            continue
        box = [min(max((cx - w / 2 - pad_left) / scale, 0), width),
               min(max((cy - h / 2 - pad_top) / scale, 0), height),
               min(max((cx + w / 2 - pad_left) / scale, 0), width),
               min(max((cy + h / 2 - pad_top) / scale, 0), height)]
        if box[2] - box[0] > 1 and box[3] - box[1] > 1:
            candidates.append((float(confidence[i]), int(best[i]), box))
    candidates.sort(key=lambda c: -c[0])
    if len(candidates) > 200:
        return _nms_fast(candidates, nms_iou, max_detections)
    result = []
    for candidate in candidates:
        if all(p[1] != candidate[1] or iou(p[2], candidate[2]) <= nms_iou for p in result):
            result.append(candidate)
            if len(result) == max_detections:
                break
    return result


def _nms_fast(candidates, nms_iou, max_detections):
    """The same greedy class-wise NMS, vectorised for the mAP floor (0.001)."""
    import numpy as np

    boxes = np.array([c[2] for c in candidates], dtype=np.float64)
    classes = np.array([c[1] for c in candidates])
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    alive = np.ones(len(candidates), dtype=bool)
    result = []
    for i in range(len(candidates)):
        if not alive[i]:
            continue
        result.append(candidates[i])
        if len(result) == max_detections:
            break
        rest = np.flatnonzero(alive[i + 1:]) + i + 1
        rest = rest[classes[rest] == classes[i]]
        if rest.size == 0:
            continue
        ix = np.clip(np.minimum(boxes[rest, 2], boxes[i, 2]) - np.maximum(boxes[rest, 0], boxes[i, 0]), 0, None)
        iy = np.clip(np.minimum(boxes[rest, 3], boxes[i, 3]) - np.maximum(boxes[rest, 1], boxes[i, 1]), 0, None)
        inter = ix * iy
        union = areas[rest] + areas[i] - inter
        overlap = np.where(union > 0, inter / np.where(union > 0, union, 1), 0)
        alive[rest[overlap > nms_iou]] = False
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


def portrait_crop(image, truth):
    """Centred PORTRAIT (9:16) crop of a photo and the labels kept in it: a
    label stays when at least half of its box is inside, clipped to the crop.
    A photo already narrower than 9:16 is kept whole."""
    width, height = image.size
    crop_width = min(width, round(height * PORTRAIT[0] / PORTRAIT[1]))
    left = (width - crop_width) // 2
    kept = []
    for cls, (x1, y1, x2, y2) in truth:
        area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
        cx1, cx2 = max(x1, left), min(x2, left + crop_width)
        if area <= 0 or cx2 - cx1 < 1 or (cx2 - cx1) * (y2 - y1) < 0.5 * area:
            continue
        kept.append((cls, [cx1 - left, y1, cx2 - left, y2]))
    return image.crop((left, 0, left + crop_width, height)), kept


def frames_label(args) -> str:
    """What each evaluated image is: the photo or its portrait crop."""
    return "portrait 9:16 crops" if getattr(args, "portrait", False) else "photos"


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


def read_image_list(path: Path) -> list[str]:
    """Image names, one per line; blank lines and # comments are skipped."""
    names = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(Path(line).name)
    return names


def image_names(args) -> list[str]:
    if getattr(args, "image_list", None):
        return read_image_list(args.image_list)
    if args.split == "test" and not args.all_images:
        return [n for n in (QUALITY / "manifest.txt").read_text().split() if n]
    return sorted(p.name for p in (args.dataset / args.split / "images").iterdir()
                  if p.suffix.lower() in {".jpg", ".jpeg", ".png"})


DART_BRIDGE = ROOT / "build" / "yolo_bridge.exe"


class DartPreprocessor:
    """The app's own NV21 preprocessor (lib/services/yolo_preprocessor.dart)
    through tool/tz13_yolo_bridge.dart; the photo is packed as full-range
    BT.601 NV21 like a camera frame (evaluate_person.nv21). Build it once:
        dart compile exe tool/tz13_yolo_bridge.dart -o build/yolo_bridge.exe"""

    def __init__(self, executable: Path = DART_BRIDGE, scratch: Path | None = None):
        import os

        import evaluate_person

        # One folder per process: two evaluations at once must not share files.
        scratch = scratch or ROOT / "build" / "bridge_scratch" / str(os.getpid())

        if not Path(executable).is_file():
            raise SystemExit(f"{executable} not found: dart compile exe tool/tz13_yolo_bridge.dart -o {executable}")
        scratch.mkdir(parents=True, exist_ok=True)
        self.raw, self.tensor = scratch / "frame.nv21", scratch / "input.f32"
        self.bridge = evaluate_person.DartBridge(executable)
        self.nv21 = evaluate_person.nv21

    def __call__(self, image, nhwc: bool):
        import numpy as np

        rgb = image.convert("RGB")
        packed, stride = self.nv21(rgb)
        self.raw.write_bytes(packed)
        geometry = self.bridge.call(op="prepare", input=str(self.raw), output=str(self.tensor),
                                    width=rgb.width, height=rgb.height, stride=int(stride), nhwc=bool(nhwc),
                                    side=INPUT_SIZE, input_width=INPUT_WIDTH, input_height=INPUT_HEIGHT)
        shape = (INPUT_HEIGHT, INPUT_WIDTH, 3) if nhwc else (3, INPUT_HEIGHT, INPUT_WIDTH)
        tensor = np.fromfile(self.tensor, dtype=np.float32).reshape(shape)
        return tensor, geometry["scale"], geometry["pad_left"], geometry["pad_top"]

    def close(self):
        self.bridge.close()


def inferences(args):
    """Yields (raw model output, decode geometry, ground truth) per image.
    ``args.pipeline`` "dart" preprocesses with the app's Dart code, "python"
    with letterbox(); ``args.portrait`` evaluates portrait_crop() of each
    photo."""
    import numpy as np
    from PIL import Image

    names = image_names(args)
    interpreter = interpreter_for(args.model, args.threads)
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    channels_first = list(input_detail["shape"])[1] == 3
    images = args.dataset / args.split / "images"
    labels = args.dataset / args.split / "labels"
    dart = DartPreprocessor() if getattr(args, "pipeline", "python") == "dart" else None
    try:
        for index, name in enumerate(names):
            with Image.open(images / name) as image:
                truth = ground_truth(labels / (Path(name).stem + ".txt"), *image.size)
                if getattr(args, "portrait", False):
                    image, truth = portrait_crop(image, truth)
                width, height = image.size
                if dart is not None:
                    tensor, scale, pad_left, pad_top = dart(image, nhwc=not channels_first)
                else:
                    tensor, scale, pad_left, pad_top = letterbox(image)
                    if channels_first:
                        tensor = tensor.transpose(2, 0, 1)
            interpreter.set_tensor(input_detail["index"], tensor[None].astype(np.float32))
            interpreter.invoke()
            yield (interpreter.get_tensor(output_detail["index"]).copy(),
                   (scale, pad_left, pad_top, width, height), truth)
            if (index + 1) % 50 == 0:
                print(f"  {index + 1}/{len(names)} images", file=sys.stderr)
    finally:
        if dart is not None:
            dart.close()


def run_model(args, confidence_floor=CONFIDENCE, *, raw=False, nms_iou=NMS_IOU, max_detections=MAX_DETECTIONS):
    """Yields (matched predictions, ground-truth classes) per image; with
    ``raw``, (predictions, ground truth) for mAP."""
    for output, geometry, truth in inferences(args):
        predictions = decode(output, *geometry, confidence_floor, nms_iou, max_detections)
        if raw:
            yield predictions, truth
        else:
            yield match(predictions, truth), [cls for cls, _ in truth]


def operating_thresholds(config: dict = CONFIG) -> list[float]:
    """Per model class: the app's warning threshold, or the minimum shown for
    context classes (road, building, signs, crosswalk)."""
    rules = app_thresholds(config)
    return [rules.get(name, config["context_min_confidence"]) for name in CLASS_NAMES]


def evaluate(args) -> dict:
    operating = operating_thresholds()
    tp = [0] * len(CLASS_NAMES)
    fp = [0] * len(CLASS_NAMES)
    gt_count = [0] * len(CLASS_NAMES)
    images = 0
    for matched, truth in run_model(args):
        images += 1
        for cls in truth:
            gt_count[cls] += 1
        # Matching is score-ordered, so cutting after matching equals matching
        # only the boxes above each class threshold.
        for score, cls, hit in matched:
            if score < operating[cls]:
                continue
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
        "settings": {"input": input_label(), "frames": frames_label(args),
                     "pipeline": getattr(args, "pipeline", "python"), "confidence": CONFIDENCE,
                     "nms_iou": NMS_IOU, "match_iou": MATCH_IOU,
                     "thresholds": "per class, assets/config/safety_thresholds.json"},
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


def recommend(curve: list[dict], min_precision: float = 0.0, tie: str = TIE) -> dict | None:
    """Highest F2. A tie goes to the lower threshold (more recall; the
    config's selection rule, also used by select_thresholds.py) or, with
    tie="higher", to the higher one (fewer false alarms)."""
    eligible = [row for row in curve if row["f2"] is not None
                and (row["precision"] or 0.0) >= min_precision]
    sign = -1 if tie == "lower" else 1
    return max(eligible, key=lambda row: (row["f2"], sign * row["threshold"]), default=None)


def app_thresholds(config: dict | None = None) -> dict[str, float]:
    """Warning thresholds the app uses now (assets/config/safety_thresholds.json),
    keyed by the model's class name. Context classes (road, building, signs,
    crosswalk) have no rule and are not tuned."""
    config = CONFIG if config is None else config
    return {safety_config.model_name(key): float(value) for key, value in config["classes"].items()}


def parse_config_thresholds(text: str) -> dict[str, float]:
    """app_thresholds() for the text of a safety_thresholds.json (e.g. from git)."""
    config = json.loads(text)
    return {safety_config.model_name(key): float(value) for key, value in config["classes"].items()}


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
                thresholds=SWEEP, min_precision: float = 0.0, tie: str = TIE) -> dict:
    """``per_class``: class name -> [(score, is_true_positive)]."""
    classes = {}
    for name, current in rules.items():
        scored, gt = per_class.get(name, []), gt_count.get(name, 0)
        curve = [metrics_at(scored, gt, t) for t in thresholds]
        best = recommend(curve, min_precision, tie)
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
        "subset": ("list " + Path(args.image_list).name if getattr(args, "image_list", None)
                   else "manifest" if args.split == "test" and not args.all_images else "all"),
        "pipeline": getattr(args, "pipeline", "python"),
        "frames": frames_label(args),
        "input": input_label(),
        "app_decode_threshold": CONFIDENCE,
        "tie": TIE,
        "min_precision": args.min_precision,
        "note": ("Single-image metrics. The app also needs 2 of 3 frames to confirm a warning, "
                 "which removes many one-frame false positives, so precision on the street is "
                 "higher than here. Tune on 'valid', confirm on the cleaned 'test' once; never "
                 "change a threshold from a low_support class alone."),
        "classes": tune_report(per_class, gt_count, rules, SWEEP, args.min_precision),
    }


def print_tuning(report: dict) -> None:
    def cell(row):
        if not row:
            return f"{'-':>27}"
        def pct(v):
            return "  - " if v is None else f"{v:4.2f}"
        return f"{row['threshold']:5.2f}  R={pct(row['recall'])} P={pct(row['precision'])} F2={pct(row['f2'])}"

    print(f"{report['split']}: {report['images']} images ({report['subset']}, "
          f"{report.get('frames', 'photos')}), min precision {report['min_precision']}")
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


# ---------------------------------------------------------------- mAP

def match_map(predictions, truth, ious=MAP_IOUS):
    """True-positive matrix (predictions x IoU thresholds), matched the way
    Ultralytics' DetectionValidator does: within a class, pairs by highest IoU,
    each prediction and each label used once (predictions sorted by score)."""
    import numpy as np

    correct = np.zeros((len(predictions), len(ious)), dtype=bool)
    if not predictions or not truth:
        return correct
    overlap = np.array([[iou(p[2], box) if p[1] == cls else 0.0 for p in predictions] for cls, box in truth])
    for k, threshold in enumerate(ious):
        label, det = np.nonzero(overlap >= threshold)
        if not label.size:
            continue
        matches = np.stack([label, det, overlap[label, det]], axis=1)
        if matches.shape[0] > 1:
            matches = matches[matches[:, 2].argsort()[::-1]]
            matches = matches[np.unique(matches[:, 1], return_index=True)[1]]
            matches = matches[np.unique(matches[:, 0], return_index=True)[1]]
        correct[matches[:, 1].astype(int), k] = True
    return correct


def average_precision(recall, precision) -> float:
    """101-point interpolated AP, as Ultralytics 8.3 compute_ap: precision
    falls to 0 right after the highest recall reached."""
    import numpy as np

    mrec = np.concatenate(([0.0], recall, [recall[-1] if len(recall) else 1.0], [1.0]))
    mpre = np.concatenate(([1.0], precision, [0.0], [0.0]))
    mpre = np.flip(np.maximum.accumulate(np.flip(mpre)))
    x = np.linspace(0, 1, 101)
    trapezoid = getattr(np, "trapezoid", None) or np.trapz
    return float(trapezoid(np.interp(x, mrec, mpre), x))


def map_from(records) -> dict:
    """``records``: (predictions, truth) per image -> mAP50, mAP50-95 and per class."""
    import numpy as np

    correct, scores, classes, target = [], [], [], []
    images = 0
    for predictions, truth in records:
        images += 1
        correct.append(match_map(predictions, truth))
        scores.extend(p[0] for p in predictions)
        classes.extend(p[1] for p in predictions)
        target.extend(cls for cls, _ in truth)
    tp = np.concatenate(correct) if correct else np.zeros((0, len(MAP_IOUS)), dtype=bool)
    scores, classes, target = np.array(scores), np.array(classes, dtype=int), np.array(target, dtype=int)
    order = np.argsort(-scores, kind="stable")
    tp, classes = tp[order], classes[order]
    per_class = {}
    for cls in np.unique(target):
        labels = int((target == cls).sum())
        hits = tp[classes == cls]
        tpc = hits.cumsum(0)
        fpc = (1 - hits).cumsum(0)
        recall = tpc / (labels + 1e-16)
        precision = tpc / np.maximum(tpc + fpc, 1e-16)
        ap = [average_precision(recall[:, k], precision[:, k]) if len(hits) else 0.0
              for k in range(len(MAP_IOUS))]
        per_class[CLASS_NAMES[cls]] = {"gt": labels, "ap50": round(ap[0], 4), "ap50_95": round(float(np.mean(ap)), 4)}
    values = list(per_class.values())
    return {
        "images": images,
        "map50": round(float(np.mean([v["ap50"] for v in values])), 4) if values else None,
        "map50_95": round(float(np.mean([v["ap50_95"] for v in values])), 4) if values else None,
        "classes": per_class,
    }


def mean_ap(args) -> dict:
    result = map_from(run_model(args, MAP_CONFIDENCE, raw=True, nms_iou=MAP_NMS_IOU,
                                max_detections=MAP_MAX_DETECTIONS))
    return {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "split": args.split,
        "subset": ("list " + Path(args.image_list).name if getattr(args, "image_list", None)
                   else "manifest" if args.split == "test" and not args.all_images else "all"),
        "pipeline": getattr(args, "pipeline", "python"),
        "frames": frames_label(args),
        "protocol": {"input": input_label(), "letterbox": "app (pad 114, centred)", "confidence": MAP_CONFIDENCE,
                     "nms_iou": MAP_NMS_IOU, "max_detections": MAP_MAX_DETECTIONS, "class": "argmax, as the app",
                     "ap": "101-point, IoU 0.50:0.95, Ultralytics matching"},
        **result,
    }


# ---------------------------------------------------------------- tables

def _counts_row(tp: int, fp: int, fn: int, images: int) -> dict:
    def ratio(a, b):
        return round(a / b, 4) if b else None

    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    f1 = ratio(2 * tp, 2 * tp + fp + fn)
    value = f2(tp, fp, fn)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1,
            "f2": None if value is None else round(value, 4), "fp_per_image": ratio(fp, images)}


def tables_from(records, rules: dict[str, float], thresholds=SWEEP, focus: str = "Person") -> dict:
    """``records``: (matched at the decode floor, truth classes, raw mAP
    predictions, truth boxes) per image. Table III: ``focus`` at every
    threshold. Table IV: each warning class at its app threshold, plus the
    micro-averaged "all" row and the macro mAP over the warning classes."""
    records = list(records)
    images = len(records)
    scored = {name: [] for name in CLASS_NAMES}
    gt = {name: 0 for name in CLASS_NAMES}
    for matched, truth_classes, _, _ in records:
        for cls in truth_classes:
            gt[CLASS_NAMES[cls]] += 1
        for score, cls, hit in matched:
            scored[CLASS_NAMES[cls]].append((score, hit))
    ap = map_from((predictions, truth) for _, _, predictions, truth in records)

    def at(name, threshold):
        tp = sum(1 for s, hit in scored[name] if s >= threshold and hit)
        fp = sum(1 for s, hit in scored[name] if s >= threshold and not hit)
        return _counts_row(tp, fp, gt[name] - tp, images)

    table3 = [{"threshold": t, "operating": abs(t - rules[focus]) < 1e-9, **at(focus, t)} for t in thresholds]
    table4, total = [], [0, 0, 0]
    for name in sorted(rules, key=lambda n: -gt[n]):
        row = at(name, rules[name])
        total = [total[0] + row["tp"], total[1] + row["fp"], total[2] + row["fn"]]
        aps = ap["classes"].get(name, {"ap50": None, "ap50_95": None})  # no labels: no AP
        table4.append({"class": name, "gt": gt[name], "threshold": rules[name],
                       "low_support": gt[name] < MIN_GT_FOR_CLASS_GATE, **row,
                       "ap50": aps["ap50"], "ap50_95": aps["ap50_95"]})

    def mean(key):
        values = [r[key] for r in table4 if r["gt"] > 0]
        return round(sum(values) / len(values), 4) if values else None

    table4.append({"class": f"all {len(rules)} classes", "gt": sum(gt[n] for n in rules), "threshold": None,
                   "low_support": False, **_counts_row(*total, images),
                   "ap50": mean("ap50"), "ap50_95": mean("ap50_95")})
    # Every warning class at every grid threshold: other thresholds (e.g. the
    # app's earlier ones) can be reported from this one run, never selected.
    curves = {name: [{"threshold": t, **at(name, t)} for t in thresholds] for name in rules}
    return {"images": images, "table3": {"class": focus, "rows": table3}, "table4": table4, "curves": curves,
            "map_all_classes": {"map50": ap["map50"], "map50_95": ap["map50_95"], "classes": len(ap["classes"])}}


def tables(args) -> dict:
    """One pass over the images: each output is decoded twice, as the app
    does (floor, NMS 0.45, 40 boxes) and as YOLO val does for mAP."""
    rules = app_thresholds()
    floor = min(min(SWEEP), CONFIDENCE) - 1e-6

    def records():
        for output, geometry, truth in inferences(args):
            app = decode(output, *geometry, floor, NMS_IOU, MAX_DETECTIONS)
            val = decode(output, *geometry, MAP_CONFIDENCE, MAP_NMS_IOU, MAP_MAX_DETECTIONS)
            yield match(app, truth), [cls for cls, _ in truth], val, truth

    return {
        "model_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        "config_sha256": hashlib.sha256(safety_config.CONFIG_PATH.read_bytes()).hexdigest(),
        "split": args.split,
        "subset": ("list " + Path(args.image_list).name if getattr(args, "image_list", None)
                   else "manifest" if args.split == "test" and not args.all_images else "all"),
        "pipeline": getattr(args, "pipeline", "python"),
        "frames": frames_label(args),
        "input": input_label(),
        "protocol": {"match_iou": MATCH_IOU, "app_decode": {"confidence": CONFIDENCE, "nms_iou": NMS_IOU,
                                                            "max_detections": MAX_DETECTIONS},
                     "map_decode": {"confidence": MAP_CONFIDENCE, "nms_iou": MAP_NMS_IOU,
                                    "max_detections": MAP_MAX_DETECTIONS},
                     "thresholds": "assets/config/safety_thresholds.json (selected on validation)"},
        **tables_from(records(), rules),
    }


def tables_markdown(report: dict) -> str:
    def v(x):
        return "-" if x is None else f"{x:.3f}" if isinstance(x, float) else str(x)

    head = (f"{report['split']} ({report['subset']}, {report['images']} images), "
            f"pipeline {report['pipeline']}, model {report['model_sha256'][:12]}")
    lines = [f"# Tables III and IV", "", head, "",
             f"## Table III. {report['table3']['class']}: every threshold", "",
             "| thr | TP | FP | FN | P | R | F1 | F2 | FP/img |", "|---|---|---|---|---|---|---|---|---|"]
    for r in report["table3"]["rows"]:
        mark = " **(app)**" if r["operating"] else ""
        lines.append(f"| {r['threshold']:.2f}{mark} | {r['tp']} | {r['fp']} | {r['fn']} | {v(r['precision'])} | "
                     f"{v(r['recall'])} | {v(r['f1'])} | {v(r['f2'])} | {v(r['fp_per_image'])} |")
    lines += ["", "## Table IV. Per class at the app's thresholds", "",
              "| class | GT | thr | P | R | F1 | F2 | AP50 | AP50-95 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in report["table4"]:
        name = r["class"] + (" *" if r["low_support"] else "")
        lines.append(f"| {name} | {r['gt']} | {v(r['threshold'])} | {v(r['precision'])} | {v(r['recall'])} | "
                     f"{v(r['f1'])} | {v(r['f2'])} | {v(r['ap50'])} | {v(r['ap50_95'])} |")
    m = report["map_all_classes"]
    lines += ["", f"\\* fewer than {MIN_GT_FOR_CLASS_GATE} objects. The last row: P/R/F1/F2 summed over the "
              "warning classes (micro), AP averaged over them (macro). "
              f"mAP over all {m['classes']} classes with labels: mAP50 {v(m['map50'])}, "
              f"mAP50-95 {v(m['map50_95'])}.", ""]
    return "\n".join(lines)


def compare(current: dict, baseline: dict) -> list[str]:
    failures = []
    # Older baselines carry neither field: square photos, python letterbox.
    for key, default in (("frames", "photos"), ("pipeline", "python")):
        ours, theirs = current["settings"].get(key, default), baseline["settings"].get(key, default)
        if ours != theirs:
            return [f"baseline was made on {key} {theirs!r}, this run uses {ours!r}"]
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--baseline", type=Path,
                        help="default tool/quality/baseline.json, with --portrait baseline_portrait.json")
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
    parser.add_argument("--image-list", type=Path,
                        help="evaluate only these image names (e.g. tool/quality/test_clean.txt)")
    parser.add_argument("--pipeline", choices=("python", "dart"),
                        help="dart: the app's NV21 preprocessor through tool/tz13_yolo_bridge.dart "
                             "(build/yolo_bridge.exe); python: the letterbox() mirror. Default: dart for "
                             "--tune-thresholds, --map and --tables, python for the recall gate")
    parser.add_argument("--portrait", action="store_true",
                        help="evaluate a centred 9:16 crop of each photo, the shape of the phone's frame "
                             "(labels kept when at least half inside); use it for a rectangular input")
    parser.add_argument("--map", action="store_true", help="mAP50 and mAP50-95 instead of gating")
    parser.add_argument("--map-out", type=Path, help="with --map: write the JSON here")
    parser.add_argument("--tables", type=Path, metavar="STEM",
                        help="Tables III/IV and mAP in one pass: writes STEM.json and STEM.md")
    parser.add_argument("--rerun-test", action="store_true",
                        help="with --tables on the test split: allow overwriting an existing result")
    args = parser.parse_args(argv)
    if args.baseline is None:
        args.baseline = QUALITY / ("baseline_portrait.json" if args.portrait else "baseline.json")
    if args.pipeline is None:
        args.pipeline = "dart" if (args.map or args.tune_thresholds or args.tables) else "python"
    if args.pipeline == "dart" and not DART_BRIDGE.is_file():
        print(f"{DART_BRIDGE} is missing: dart compile exe tool/tz13_yolo_bridge.dart -o {DART_BRIDGE} "
              "(or pass --pipeline python)", file=sys.stderr)
        return 2

    if not (args.dataset / args.split / "images").is_dir():
        print(f"Dataset not found: {args.dataset / args.split}. Download it with kagglehub or pass --dataset.",
              file=sys.stderr)
        return 2
    if args.tables:  # refused before the model is loaded
        out_json, out_md = args.tables.with_suffix(".json"), args.tables.with_suffix(".md")
        if args.split == "test" and out_json.exists() and not args.rerun_test:
            print(f"{out_json} exists: the test split is evaluated once. Pass --rerun-test only if the "
                  "thresholds and the cleaned list have not changed since.", file=sys.stderr)
            return 2
    if not args.portrait:
        interpreter_for(args.model, 1)
        if INPUT_WIDTH != INPUT_HEIGHT:
            message = (f"{args.model} has a {input_label()} input: a square photo fills only "
                       f"{min(INPUT_WIDTH, INPUT_HEIGHT)}x{min(INPUT_WIDTH, INPUT_HEIGHT)} of it. Pass --portrait "
                       "to score it on the phone's frame shape.")
            if not (args.map or args.tune_thresholds or args.tables):
                print(message, file=sys.stderr)
                return 2
            print("warning: " + message, file=sys.stderr)
    if args.tables:
        if args.split == "test" and not args.image_list:
            print("warning: the test split without --image-list tool/quality/test_clean.txt includes "
                  "near-duplicates of train/valid images", file=sys.stderr)
        report = tables(args)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        out_md.write_text(tables_markdown(report), encoding="utf-8")
        print(tables_markdown(report))
        print(f"Written: {out_json}, {out_md}")
        return 0
    if args.map:
        report = mean_ap(args)
        text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.map_out:
            args.map_out.write_text(text, encoding="utf-8")
        print(f"{report['split']} ({report['subset']}, {report['images']} images): "
              f"mAP50={report['map50']} mAP50-95={report['map50_95']}")
        return 0
    if args.tune_thresholds:
        report = tune(args)
        args.thresholds_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print_tuning(report)
        print(f"Written: {args.thresholds_out}")
        return 0
    if args.split != "test" or args.all_images or args.image_list:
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
