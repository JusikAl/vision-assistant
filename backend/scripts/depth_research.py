"""Depth research on the local dataset (scripts/depth_dataset.py manifest).

  extract   run each model once over every manifest image; write one CSV row
            per object with the raw estimate of every box statistic, plus
            per-image timings / pixel metrics and resource use.
  analyze   from those CSVs: model comparison, Indoor vs Outdoor, box
            statistics, calibration methods (fit on calibration scenes,
            scored on validation scenes and on the external phone set),
            distance ranges, scene-type detection and model switching.

Measured accuracy uses only rows with a measured distance (tape, Kinect
mask, laser). Everything is written to experiments/results/depth_research/.

  python scripts/depth_research.py extract --models indoor-small,outdoor-small,indoor-base,outdoor-base
  python scripts/depth_research.py analyze
"""
import argparse
import csv
import json
import math
import os
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

import depth_dataset  # noqa: E402
import depth_roi  # noqa: E402

OUT = BACKEND / "experiments" / "results" / "depth_research"
MODELS = {
    "indoor-small": "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf",
    "outdoor-small": "depth-anything/Depth-Anything-V2-Metric-Outdoor-Small-hf",
    "indoor-base": "depth-anything/Depth-Anything-V2-Metric-Indoor-Base-hf",
    "outdoor-base": "depth-anything/Depth-Anything-V2-Metric-Outdoor-Base-hf",
}
ROD = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
       "/versions/4/ROD-Dataset/dataset/test/images")
ROD_MANIFEST = BACKEND.parent / "tool" / "quality" / "manifest.txt"
# YOLO (ROD) classes that only occur outdoors.
OUTDOOR_CUES = {"car", "bus", "truck", "motorcycle", "road", "building", "pedestrian crosswalk",
                "traffic sign", "tree", "electrical pole", "manhole", "guard rail", "traffic cone",
                "teraffic barrel", "fire hydrant", "bicycle rack", "electrical box"}
STRUCTURE = {"wall"}
METHOD = "eroded_p25"


def mad_median(values):
    median = np.median(values)
    mad = np.median(np.abs(values - median)) * 1.4826
    if mad == 0:
        return float(median)
    kept = values[np.abs(values - median) <= 2.5 * mad]
    return float(np.median(kept if kept.size else values))


def region(depth, bbox, margin):
    h, w = depth.shape
    box = depth_roi._clamp_box(bbox, w, h)
    if box is None:
        return None
    x1, y1, x2, y2 = depth_roi._inner_box(box, margin)
    values = depth[y1:y2, x1:x2]
    values = values[np.isfinite(values) & (values > 0)]
    return values if values.size >= depth_roi.MIN_VALID_PIXELS else None


def stat(fn, margin):
    def run(depth, bbox, others):
        values = region(depth, bbox, margin)
        return None if values is None else float(fn(values))
    return run


METHODS = {
    "center_px": lambda d, b, o: (lambda v: float(v) if v > 0 else None)(
        d[min(d.shape[0] - 1, int((b[1] + b[3]) / 2)), min(d.shape[1] - 1, int((b[0] + b[2]) / 2))]),
    "median_full": stat(np.median, 0.0),
    "median_inner": stat(np.median, 0.25),  # the estimator before the first audit
    "p10_inner": stat(lambda v: np.percentile(v, 10), 0.25),
    "p25_inner": stat(lambda v: np.percentile(v, 25), 0.25),
    "p40_inner": stat(lambda v: np.percentile(v, 40), 0.25),
    "p25_full": stat(lambda v: np.percentile(v, 25), 0.0),
    "central_roi_median": stat(np.median, 0.4),
    "eroded_p25": stat(lambda v: np.percentile(v, 25), 0.1),
    "mad_filtered_median": stat(mad_median, 0.25),
    "current": lambda d, b, o: depth_roi.object_distance(d, b, o),  # p25 inner + occluders
}


def bbox_of(row):
    return [float(v) for v in row["bbox"].split()] if row.get("bbox") else None


def tags(row, others, width, height):
    x1, y1, x2, y2 = bbox_of(row)
    small = (x2 - x1) * (y2 - y1) < 0.02 * width * height
    border = x1 <= 2 or y1 <= 2 or x2 >= width - 2 or y2 >= height - 2
    overlap = any(
        max(0, min(x2, o[2]) - max(x1, o[0])) * max(0, min(y2, o[3]) - max(y1, o[1])) > 0.05 * (x2 - x1) * (y2 - y1)
        for o in others)
    return small, border, overlap


class Model:
    def __init__(self, model_id):
        import torch
        from transformers import AutoImageProcessor, AutoModelForDepthEstimation

        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.dtype = torch.float16 if self.device == "cuda" else torch.float32
        if self.device == "cuda":
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()
        started = time.perf_counter()
        self.processor = AutoImageProcessor.from_pretrained(model_id, use_fast=True)
        self.model = AutoModelForDepthEstimation.from_pretrained(model_id).to(self.device, self.dtype).eval()
        self.sync()
        self.load_ms = (time.perf_counter() - started) * 1000
        self.params_m = sum(p.numel() for p in self.model.parameters()) / 1e6

    def sync(self):
        if self.device == "cuda":
            self.torch.cuda.synchronize()

    def predict(self, image):
        with self.torch.inference_mode():
            t0 = time.perf_counter()
            inputs = self.processor(images=image, return_tensors="pt").to(self.device)
            inputs["pixel_values"] = inputs["pixel_values"].to(self.dtype)
            self.sync()
            t1 = time.perf_counter()
            outputs = self.model(**inputs)
            self.sync()
            t2 = time.perf_counter()
            depth = self.processor.post_process_depth_estimation(
                outputs, target_sizes=[(image.height, image.width)])[0]["predicted_depth"].float().cpu().numpy()
            t3 = time.perf_counter()
        return depth, ((t1 - t0) * 1000, (t2 - t1) * 1000, (t3 - t2) * 1000)


def pixel_metrics(pred, gt, scene_type):
    limit = 10.0 if scene_type == "indoor" else 80.0
    valid = np.isfinite(gt) & (gt > 0.3) & (gt < limit) & np.isfinite(pred) & (pred > 0)
    if valid.sum() < 100:
        return {}
    p, g = pred[valid], gt[valid]
    ratio = np.maximum(p / g, g / p)
    near = valid & (gt <= 5)
    out = {"abs_rel": float(np.mean(np.abs(p - g) / g)), "delta1": float(np.mean(ratio < 1.25)),
           "rmse": float(np.sqrt(np.mean((p - g) ** 2))),
           "scale_median": float(np.median(g) / np.median(p))}
    if near.sum() >= 100:
        out["mae_0_5m"] = float(np.mean(np.abs(pred[near] - gt[near])))
    return out


def cmd_pixels(args):
    """Pixel-level metrics on every DIODE frame (also those without YOLO
    objects): measured laser depth, no box statistic involved."""
    from PIL import Image

    data = depth_dataset.ROOT / "data" / "diode"
    frames = sorted(p for p in data.glob("*.jpg") if (data / f"{p.stem}_depth.npy").exists())
    OUT.mkdir(parents=True, exist_ok=True)
    for name in args.models.split(","):
        model = Model(MODELS[name])
        with (OUT / f"pixels_{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["image", "scene_type", "abs_rel", "delta1", "rmse", "mae_0_5m", "scale_median"])
            for path in frames:
                scene_type = "outdoor" if "_outdoor_" in path.name else "indoor"
                with Image.open(path) as opened:
                    depth, _ = model.predict(opened.convert("RGB"))
                gt = np.load(data / f"{path.stem}_depth.npy").astype(np.float32)
                m = pixel_metrics(depth, gt, scene_type)
                w.writerow([path.name, scene_type, *(f"{m[k]:.4f}" if k in m else "" for k in
                                                    ("abs_rel", "delta1", "rmse", "mae_0_5m", "scale_median"))])
        print(name, "pixels done", file=sys.stderr)
        del model


def cmd_extract(args):
    import psutil
    from PIL import Image
    from ultralytics import YOLO

    rows = [r for r in depth_dataset.read_manifest() if r["bbox"] and r["actual_distance_m"]]
    if args.sources:
        rows = [r for r in rows if r["source"] in args.sources.split(",")]
    by_image = defaultdict(list)
    for row in rows:
        by_image[row["image_path"]].append(row)
    images = sorted(by_image)
    rod = [ROD / n for n in ROD_MANIFEST.read_text().split()[: args.rod]] if args.rod else []
    OUT.mkdir(parents=True, exist_ok=True)

    # Scene cues from YOLO, once per image (independent of the depth model).
    yolo = YOLO(str(BACKEND / "models" / "yolo11n_rod.pt"))
    with (OUT / "scene_cues.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["image_path", "scene_type", "yolo_classes"])
        for path, scene_type in [(p, by_image[p][0]["scene_type"]) for p in images] + [(str(p), "outdoor") for p in rod]:
            result = yolo.predict(str(BACKEND / path) if not Path(path).is_absolute() else path,
                                  conf=0.35, imgsz=640, verbose=False)[0]
            names = sorted({result.names[int(c)].lower() for c in result.boxes.cls.tolist()})
            writer.writerow([path, scene_type, "|".join(names)])
    del yolo

    process = psutil.Process()
    resources = {}
    for name in args.models.split(","):
        model = Model(MODELS[name])
        timings = []
        sample_file = (OUT / f"samples_{name}.csv").open("w", newline="", encoding="utf-8")
        image_file = (OUT / f"images_{name}.csv").open("w", newline="", encoding="utf-8")
        samples = csv.writer(sample_file)
        samples.writerow(["sample_id", "source", "scene_id", "scene_type", "object_class", "split",
                          "distance_method", "gt", "small", "border", "overlap", "oracle_mask_median",
                          *METHODS])
        image_rows = csv.writer(image_file)
        image_rows.writerow(["image_path", "source", "scene_type", "pred_median", "pred_p90",
                             "abs_rel", "delta1", "rmse", "mae_0_5m", "scale_median"])
        all_paths = [(p, by_image[p]) for p in images] + [(str(p), None) for p in rod]
        for index, (path, objects) in enumerate(all_paths):
            full = Path(path) if Path(path).is_absolute() else BACKEND / path
            with Image.open(full) as opened:
                image = opened.convert("RGB")
            depth, t = model.predict(image)
            if index >= 3:
                timings.append(t)
            source = objects[0]["source"] if objects else "rod_street"
            scene_type = objects[0]["scene_type"] if objects else "outdoor"
            metrics = {}
            if objects and objects[0].get("gt_depth_path"):
                gt = np.load(BACKEND / objects[0]["gt_depth_path"]).astype(np.float32)
                metrics = pixel_metrics(depth, gt, scene_type)
            image_rows.writerow([path, source, scene_type, f"{np.median(depth):.3f}",
                                 f"{np.percentile(depth, 90):.3f}",
                                 *(f"{metrics[k]:.4f}" if k in metrics else "" for k in
                                   ("abs_rel", "delta1", "rmse", "mae_0_5m", "scale_median"))])
            for row in objects or []:
                others = [bbox_of(o) for o in objects if o is not row and o["object_class"] not in STRUCTURE]
                bbox = bbox_of(row)
                values = []
                for fn in METHODS.values():
                    try:
                        v = fn(depth, bbox, others)
                    except (IndexError, ValueError):
                        v = None
                    values.append("" if v is None or not math.isfinite(v) else f"{v:.4f}")
                oracle = ""
                if row.get("gt_mask_path"):
                    mask = np.asarray(Image.open(BACKEND / row["gt_mask_path"])) > 0
                    oracle = f"{float(np.median(depth[mask])):.4f}"
                small, border, overlap = tags(row, others, image.width, image.height)
                samples.writerow([row["sample_id"], row["source"], row["scene_id"], row["scene_type"],
                                  row["object_class"], row.get("split", ""), row["distance_method"],
                                  row["actual_distance_m"], int(small), int(border), int(overlap),
                                  oracle, *values])
        sample_file.close()
        image_file.close()
        t = np.array(timings)
        resources[name] = {
            "model_id": MODELS[name], "params_m": round(model.params_m, 1),
            "load_ms": round(model.load_ms, 1), "device": model.device, "dtype": str(model.dtype),
            "images": len(all_paths),
            "preprocess_ms_p50": round(float(np.median(t[:, 0])), 2),
            "inference_ms_p50": round(float(np.median(t[:, 1])), 2),
            "inference_ms_p95": round(float(np.percentile(t[:, 1], 95)), 2),
            "postprocess_ms_p50": round(float(np.median(t[:, 2])), 2),
            "total_ms_p50": round(float(np.median(t.sum(1))), 2),
            "total_ms_p95": round(float(np.percentile(t.sum(1), 95)), 2),
            "fps_depth_only": round(1000 / float(np.median(t.sum(1))), 1),
            "gpu_peak_allocated_mb": round(model.torch.cuda.max_memory_allocated() / 2 ** 20, 1)
            if model.device == "cuda" else None,
            "rss_mb": round(process.memory_info().rss / 2 ** 20, 1),
        }
        print(name, json.dumps(resources[name]), file=sys.stderr)
        del model
        import gc
        gc.collect()
    previous = json.loads((OUT / "resources.json").read_text()) if (OUT / "resources.json").exists() else {}
    previous.update(resources)
    (OUT / "resources.json").write_text(json.dumps(previous, indent=2) + "\n", "utf-8")


# ----------------------------------------------------------------- analysis

def load_samples(name):
    path = OUT / f"samples_{name}.csv"
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["gt"] = float(row["gt"])
        for key in list(METHODS) + ["oracle_mask_median"]:
            row[key] = float(row[key]) if row.get(key) else None
    return rows


def errors(pred, gt, scenes=None):
    pred, gt = np.asarray(pred, float), np.asarray(gt, float)
    if pred.size == 0:
        return {"n": 0}
    e = pred - gt
    out = {"n": int(e.size), "mae": round(float(np.mean(np.abs(e))), 3),
           "rmse": round(float(np.sqrt(np.mean(e ** 2))), 3),
           "medae": round(float(np.median(np.abs(e))), 3),
           "maxae": round(float(np.max(np.abs(e))), 3), "bias": round(float(np.mean(e)), 3),
           "abs_rel": round(float(np.mean(np.abs(e) / gt)), 3),
           "within_25pct": round(float(np.mean(np.abs(e) / gt <= 0.25)) * 100, 1)}
    if scenes is not None:
        per = defaultdict(list)
        for s, err in zip(scenes, np.abs(e)):
            per[s].append(err)
        maes = [np.mean(v) for v in per.values() if len(v) >= 3]
        if len(maes) >= 2:
            out["scene_mae_std"] = round(float(np.std(maes)), 3)
            out["scene_mae_worst"] = round(float(np.max(maes)), 3)
            out["scenes"] = len(maes)
    return out


def by_bucket(pred, gt):
    out = {}
    pred, gt = np.asarray(pred, float), np.asarray(gt, float)
    for low, high in depth_dataset.BUCKETS + [(5.0, 10.0)]:
        sel = (gt >= low) & (gt < high)
        if sel.sum():
            out[f"{low:g}-{high:g}"] = {"n": int(sel.sum()),
                                        "mae": round(float(np.mean(np.abs(pred[sel] - gt[sel]))), 3),
                                        "bias": round(float(np.mean(pred[sel] - gt[sel])), 3)}
    return out


def usable(rows, method, near=(0.3, 10.0)):
    return [r for r in rows if r[method] is not None and near[0] <= r["gt"] <= near[1]]


# Calibration methods: fit(x, y) -> callable

def fit_none(x, y):
    return lambda v: np.asarray(v, float)


def fit_scale(x, y):
    s = float(np.median(np.asarray(y) / np.asarray(x)))
    return lambda v: s * np.asarray(v, float)


def fit_linear(x, y):
    a, b = np.polyfit(x, y, 1)
    return lambda v: a * np.asarray(v, float) + b


def fit_poly2(x, y):
    c = np.polyfit(x, y, 2)
    return lambda v: np.polyval(c, np.asarray(v, float))


def fit_theil_sen(x, y):
    from sklearn.linear_model import TheilSenRegressor

    m = TheilSenRegressor(random_state=0, max_subpopulation=2000).fit(np.asarray(x)[:, None], y)
    return lambda v: m.predict(np.asarray(v, float)[:, None])


def fit_huber(x, y):
    from sklearn.linear_model import HuberRegressor

    m = HuberRegressor(epsilon=1.35).fit(np.asarray(x)[:, None], y)
    return lambda v: m.predict(np.asarray(v, float)[:, None])


def fit_log_linear(x, y):
    a, b = np.polyfit(np.log(x), np.log(y), 1)
    return lambda v: np.exp(b) * np.asarray(v, float) ** a


def fit_piecewise(x, y):
    knots = np.quantile(x, [0.25, 0.5, 0.75])

    def basis(v):
        v = np.asarray(v, float)
        return np.column_stack([np.ones_like(v), v] + [np.maximum(0, v - k) for k in knots])

    coef, *_ = np.linalg.lstsq(basis(x), y, rcond=None)
    return lambda v: basis(v) @ coef


def fit_isotonic(x, y):
    from sklearn.isotonic import IsotonicRegression

    m = IsotonicRegression(out_of_bounds="clip").fit(x, y)
    return lambda v: m.predict(np.asarray(v, float))


CALIBRATIONS = {"none (model metric)": fit_none, "scale only": fit_scale, "linear": fit_linear,
                "polynomial deg2": fit_poly2, "theil-sen (robust)": fit_theil_sen,
                "huber (robust)": fit_huber, "log-linear (power)": fit_log_linear,
                "piecewise linear": fit_piecewise, "isotonic": fit_isotonic}


def monotonic(fn, lo, hi):
    grid = np.linspace(lo, hi, 400)
    values = fn(grid)
    return bool(np.all(np.diff(values) >= -1e-9) and np.all(values > 0))


def cmd_analyze(args):
    global METHOD
    METHOD = args.method
    names = [n for n in MODELS if (OUT / f"samples_{n}.csv").exists()]
    data = {n: load_samples(n) for n in names}
    report = {"resources": json.loads((OUT / "resources.json").read_text()) if (OUT / "resources.json").exists() else {}}
    sources = sorted({r["source"] for rows in data.values() for r in rows})

    # 1. Models: raw metric output, current box statistic, per source.
    models = {}
    for name, rows in data.items():
        models[name] = {}
        for source, scene_type in sorted({(r["source"], r["scene_type"]) for r in rows}):
            sel = usable([r for r in rows if r["source"] == source and r["scene_type"] == scene_type], METHOD)
            entry = errors([r[METHOD] for r in sel], [r["gt"] for r in sel], [r["scene_id"] for r in sel])
            oracle = [r for r in sel if r["oracle_mask_median"]]
            if oracle:
                entry["oracle_mask_median"] = errors([r["oracle_mask_median"] for r in oracle], [r["gt"] for r in oracle])
            entry["ranges"] = by_bucket([r[METHOD] for r in sel], [r["gt"] for r in sel])
            models[name][f"{source}/{scene_type}"] = entry
        images = OUT / f"images_{name}.csv"
        with images.open(newline="", encoding="utf-8") as f:
            pix = defaultdict(lambda: defaultdict(list))
            for r in csv.DictReader(f):
                for k in ("abs_rel", "delta1", "mae_0_5m", "scale_median"):
                    if r[k]:
                        pix[r["source"]][k].append(float(r[k]))
        models[name]["pixel_metrics_qualitative"] = {
            s: {k: round(statistics.median(v), 3) for k, v in d.items()} for s, d in pix.items()}
        pixels = OUT / f"pixels_{name}.csv"
        if pixels.exists():
            with pixels.open(newline="", encoding="utf-8") as f:
                per = defaultdict(lambda: defaultdict(list))
                for r in csv.DictReader(f):
                    for k in ("abs_rel", "delta1", "mae_0_5m", "scale_median"):
                        if r[k]:
                            per[r["scene_type"]][k].append(float(r[k]))
            models[name]["diode_pixels_measured"] = {
                t: {"images": len(d["abs_rel"]), **{k: round(statistics.median(v), 3) for k, v in d.items()}}
                for t, d in per.items()}
    report["models"] = models

    # 2. Box statistics: per source and per difficulty tag, raw output of the
    # best-suited model for that source (no calibration involved).
    roi = {}
    for name, rows in data.items():
        roi[name] = {}
        for source in sources:
            src = [r for r in rows if r["source"] == source and r["distance_method"] != "laser_box_p25"]
            if not src:
                continue
            roi[name][source] = {}
            for method in METHODS:
                sel = usable(src, method)
                entry = errors([r[method] for r in sel], [r["gt"] for r in sel], [r["scene_id"] for r in sel])
                for tag in ("small", "border", "overlap"):
                    t = [r for r in sel if r[tag] == "1"]
                    if len(t) >= 10:
                        entry[f"mae_{tag}"] = errors([r[method] for r in t], [r["gt"] for r in t])["mae"]
                roi[name][source][method] = entry
    report["box_statistics"] = roi

    # 3. Calibration: fit on calibration scenes of one scene type, score on
    # validation scenes and on the external phone set (never fitted on).
    calib = {}
    for name, rows in data.items():
        for scene_type in ("indoor", "outdoor"):
            train = usable([r for r in rows if r["split"] == "calibration" and r["scene_type"] == scene_type
                            and r["source"] != "own_phone_tape"], METHOD)
            if len(train) < 30:
                continue
            x = np.array([r[METHOD] for r in train])
            y = np.array([r["gt"] for r in train])
            key = f"{name} / {scene_type}"
            calib[key] = {"fit_rows": len(train), "fit_scenes": len({r["scene_id"] for r in train})}
            lo, hi = np.percentile(x, 1), np.percentile(x, 99)
            for method, fitter in CALIBRATIONS.items():
                try:
                    fn = fitter(x, y)
                except Exception as error:  # noqa: BLE001
                    calib[key][method] = {"error": str(error)}
                    continue
                entry = {"monotonic_and_positive": monotonic(fn, lo, hi)}
                for label, sel in (
                    ("validation", usable([r for r in rows if r["split"] == "validation"
                                           and r["scene_type"] == scene_type
                                           and r["source"] != "own_phone_tape"], METHOD)),
                    ("phone_tape", usable([r for r in rows if r["source"] == "own_phone_tape"
                                           and r["scene_type"] == scene_type], METHOD)),
                ):
                    if not sel:
                        continue
                    pred = fn(np.array([r[METHOD] for r in sel]))
                    gt = [r["gt"] for r in sel]
                    entry[label] = errors(pred, gt, [r["scene_id"] for r in sel])
                    entry[label]["ranges"] = by_bucket(pred, gt)
                calib[key][method] = entry
    report["calibration"] = calib

    # 4. Scene type: YOLO-cue rule and depth-statistic rule.
    scene = {}
    cues = OUT / "scene_cues.csv"
    if cues.exists():
        with cues.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        truth = [r["scene_type"] for r in rows]
        guess = ["outdoor" if set(r["yolo_classes"].split("|")) & OUTDOOR_CUES else "indoor" for r in rows]
        scene["yolo_cue_rule"] = confusion(truth, guess)
        for name in names:
            with (OUT / f"images_{name}.csv").open(newline="", encoding="utf-8") as f:
                images = list(csv.DictReader(f))
            if not name.startswith("outdoor"):
                continue
            values = np.array([float(r["pred_p90"]) for r in images])
            labels = [r["scene_type"] for r in images]
            best = max(((t, confusion(labels, ["outdoor" if v > t else "indoor" for v in values])["accuracy"])
                        for t in np.linspace(3, 40, 75)), key=lambda p: p[1])
            scene[f"{name} p90 depth > {best[0]:.1f} m (threshold fitted on all; optimistic)"] = confusion(
                labels, ["outdoor" if v > best[0] else "indoor" for v in values])
    report["scene_type"] = scene

    # 5. Model switching by scene type, raw metric output, all measured rows.
    switch = {}
    pairs = [("indoor-small", "outdoor-small"), ("indoor-base", "outdoor-base")]
    for indoor, outdoor in pairs:
        if indoor not in data or outdoor not in data:
            continue
        a = {r["sample_id"]: r for r in data[indoor]}
        b = {r["sample_id"]: r for r in data[outdoor]}
        common = [k for k in a if k in b]
        for label, choose in (("always indoor", lambda r: a), ("always outdoor", lambda r: b),
                              ("by true scene type", lambda r: a if r["scene_type"] == "indoor" else b)):
            sel = [choose(a[k])[k] for k in common]
            sel = usable(sel, METHOD)
            per_type = {}
            for t in ("indoor", "outdoor"):
                s = [r for r in sel if r["scene_type"] == t]
                if s:
                    per_type[t] = errors([r[METHOD] for r in s], [r["gt"] for r in s])
            switch[f"{indoor}+{outdoor}: {label}"] = per_type
    report["model_switching"] = switch

    out = OUT / "report.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", "utf-8")
    write_tables(report)
    print(f"saved {out}", file=sys.stderr)


def confusion(truth, guess):
    pairs = list(zip(truth, guess))
    out = {"n": len(pairs), "accuracy": round(sum(t == g for t, g in pairs) / len(pairs), 3)}
    for t in ("indoor", "outdoor"):
        sel = [g for tt, g in pairs if tt == t]
        if sel:
            out[f"{t}_recall"] = round(sum(g == t for g in sel) / len(sel), 3)
    return out


def write_tables(report):
    lines = []
    for name, per_source in report["models"].items():
        for source, e in per_source.items():
            if source == "pixel_metrics_qualitative" or not e.get("n"):
                continue
            lines.append([name, source, e["n"], e["mae"], e["rmse"], e["medae"], e["maxae"], e["bias"],
                          e.get("within_25pct"), e.get("scene_mae_std")])
    with (OUT / "models.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["model", "source", "n", "mae", "rmse", "medae", "maxae", "bias", "within_25pct", "scene_mae_std"])
        w.writerows(lines)
    with (OUT / "calibration.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["model/scene", "method", "set", "n", "mae", "rmse", "medae", "maxae", "bias",
                    "scene_mae_std", "monotonic"])
        for key, methods in report["calibration"].items():
            for method, e in methods.items():
                if not isinstance(e, dict) or "monotonic_and_positive" not in e:
                    continue
                for label in ("validation", "phone_tape"):
                    if label in e:
                        v = e[label]
                        w.writerow([key, method, label, v["n"], v["mae"], v["rmse"], v["medae"], v["maxae"],
                                    v["bias"], v.get("scene_mae_std"), e["monotonic_and_positive"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("extract")
    p.add_argument("--models", default=",".join(MODELS))
    p.add_argument("--sources", help="comma-separated manifest sources (default: all)")
    p.add_argument("--rod", type=int, default=100, help="unlabelled street images for scene-type checks")
    p.set_defaults(func=cmd_extract)
    p = sub.add_parser("pixels")
    p.add_argument("--models", default=",".join(MODELS))
    p.set_defaults(func=cmd_pixels)
    p = sub.add_parser("analyze")
    p.add_argument("--method", default="eroded_p25",
                   help="box statistic for model/calibration analysis (chosen on the calibration split)")
    p.set_defaults(func=cmd_analyze)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
