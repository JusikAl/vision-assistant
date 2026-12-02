"""Offline Depth Estimation evaluation: no phone, no app, no internet.

Feeds images straight into the server's DepthService + YOLO and reports:

  measured   Frames with a tape-measured distance (experiments/depth_benchmark/
             <model>/<session>/metadata.json + frames/). Metric accuracy:
             MAE / RMSE / bias of the calibrated distance of the target
             object, per-distance spread (stability) and near/far ordering.
             Compares the old box estimator (median of the box centre) with
             the current one (depth_roi.object_distance).
  benchmark  A fixed list of street images (first N of tool/quality/
             manifest.txt from the ROD test split). Sequential latency per
             stage (mean / median / P95), memory and slowdown over the run,
             depth-map sanity (NaN / Inf / <= 0, shape) and QUALITATIVE
             checks without ground truth: lighting robustness and whether
             the lower box in the frame is the nearer one.

Usage (from backend/):
  python scripts/depth_offline_eval.py measured
  python scripts/depth_offline_eval.py benchmark --limit 100
  python scripts/depth_offline_eval.py measured --sweep   # percentile sweep
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np  # noqa: E402
from PIL import Image, ImageEnhance  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import depth_roi  # noqa: E402
from depth_calibration import calibrate_distance  # noqa: E402

MEASURED_DIR = BACKEND / "experiments" / "depth_benchmark" / "da2"
ROD_IMAGES = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
              "/versions/4/ROD-Dataset/dataset/test/images")
MANIFEST = ROOT / "tool" / "quality" / "manifest.txt"
RESULTS = BACKEND / "experiments" / "results"


def legacy_distance(depth_map, bbox):
    """The estimator used before the first audit: median of the inner 50 % box."""
    return depth_roi.object_distance(depth_map, bbox, percentile=50.0, margin=0.25)


def depth_model_id():
    from depth_service import DEPTH_MODEL_ID

    return DEPTH_MODEL_ID


def load_models():
    import torch
    from ultralytics import YOLO

    from depth_service import DepthService

    started = time.perf_counter()
    depth = DepthService()
    load_ms = (time.perf_counter() - started) * 1000
    yolo = YOLO(str(BACKEND / "models" / "yolo11n_rod.pt"))
    return torch, depth, yolo, load_ms


def detect(yolo, image):
    result = yolo.predict(image, conf=0.25, imgsz=640, verbose=False)[0]
    return [
        {
            "class_name": result.names[int(box.cls[0])],
            "confidence": float(box.conf[0]),
            "bbox": [float(v) for v in box.xyxy[0].tolist()],
        }
        for box in result.boxes
    ]


def errors(pairs):
    err = np.array([pred - gt for pred, gt in pairs], dtype=float)
    if err.size == 0:
        return {"n": 0}
    return {
        "n": int(err.size),
        "mae_m": round(float(np.abs(err).mean()), 3),
        "rmse_m": round(float(np.sqrt((err ** 2).mean())), 3),
        "bias_m": round(float(err.mean()), 3),
        "overestimate_gt_0_25m_pct": round(float((err > 0.25).mean() * 100), 1),
    }


def run_measured(args):
    _, depth, yolo, load_ms = load_models()
    sessions = sorted(p for p in MEASURED_DIR.iterdir() if (p / "metadata.json").exists())
    percentiles = [5, 10, 15, 20, 25, 30, 40, 50] if args.sweep else []
    estimators = {
        "legacy_box_median": legacy_distance,
        "current_depth_roi": depth_roi.object_distance,
    }
    for p in percentiles:
        estimators[f"p{p}"] = (lambda q: lambda d, b, o=(): depth_roi.object_distance(d, b, o, percentile=q))(p)

    samples = {name: [] for name in estimators}
    raw_by_gt = {name: {} for name in estimators}
    frames = missing = 0
    for session in sessions:
        meta = json.loads((session / "metadata.json").read_text("utf-8"))
        gt = float(meta["actual_distance_m"])
        target = (meta.get("target_class") or args.target_class).lower()
        for path in sorted((session / "frames").glob("*.jpg")):
            frames += 1
            with Image.open(path) as opened:
                image = opened.convert("RGB")
            detections = detect(yolo, image)
            targets = [d for d in detections if d["class_name"].lower() == target]
            if not targets:
                missing += 1
                continue
            chosen = max(targets, key=lambda d: d["confidence"])
            others = [d["bbox"] for d in detections if d is not chosen]
            depth_map, _ = depth.predict(image)
            for name, estimator in estimators.items():
                raw = estimator(depth_map, chosen["bbox"], others) if name != "legacy_box_median" \
                    else estimator(depth_map, chosen["bbox"])
                calibrated = calibrate_distance(raw, depth_model_id())
                raw_by_gt[name].setdefault(gt, []).append(raw)
                if calibrated is not None:
                    samples[name].append((calibrated, gt))

    report = {"mode": "measured", "frames": frames, "target_missing": missing,
              "model_load_ms": round(load_ms, 1), "estimators": {}}
    for name in estimators:
        per_gt = {}
        for gt, raws in sorted(raw_by_gt[name].items()):
            cal = [c for c, g in samples[name] if g == gt]
            per_gt[str(gt)] = {
                "raw_median": round(statistics.median(r for r in raws if r), 3),
                "calibrated_median": round(statistics.median(cal), 3) if cal else None,
                "calibrated_std_m": round(statistics.pstdev(cal), 3) if len(cal) > 1 else None,
                "valid": f"{len(cal)}/{len(raws)}",
            }
        medians = [v["raw_median"] for v in per_gt.values()]
        report["estimators"][name] = {
            **errors(samples[name]),
            "per_distance": per_gt,
            "raw_monotonic_with_distance": all(a < b for a, b in zip(medians, medians[1:])),
        }
    finish(report, args)


def percentile(values, q):
    return round(float(np.percentile(values, q)), 2) if values else None


def run_benchmark(args):
    import psutil

    torch, depth, yolo, load_ms = load_models()
    names = [n for n in MANIFEST.read_text().split() if n][: args.limit]
    images_dir = Path(args.images) if args.images else ROD_IMAGES
    process = psutil.Process()
    cuda = torch.cuda.is_available()
    if cuda:
        torch.cuda.reset_peak_memory_stats()

    stages = {"preprocess_ms": [], "inference_ms": [], "postprocess_ms": [], "depth_total_ms": [],
              "roi_ms": []}
    sanity_failures = []
    lighting_rel = []
    ordering = {"agree": 0, "pairs": 0}
    rss_start = None
    for index, name in enumerate(names):
        with Image.open(images_dir / name) as opened:
            image = opened.convert("RGB")
        detections = detect(yolo, image)
        depth_map, depth_ms = depth.predict(image)
        if index == 0:
            rss_start = process.memory_info().rss  # after warm-up allocations
        if index >= args.warmup:
            for key, value in depth.last_timings.items():
                stages[key].append(value)
            stages["depth_total_ms"].append(depth_ms)

        if depth_map.shape != (image.height, image.width):
            sanity_failures.append(f"{name}: shape {depth_map.shape}")
        if not np.isfinite(depth_map).all() or (depth_map <= 0).any():
            sanity_failures.append(f"{name}: NaN/Inf/non-positive depth")

        boxes = [d["bbox"] for d in detections]
        started = time.perf_counter()
        distances = [depth_roi.object_distance(depth_map, b, boxes[:i] + boxes[i + 1:])
                     for i, b in enumerate(boxes)]
        if index >= args.warmup:
            stages["roi_ms"].append((time.perf_counter() - started) * 1000)
        for value in distances:
            calibrated = calibrate_distance(value, depth_model_id())
            if value is not None and not (math.isfinite(value) and value > 0):
                sanity_failures.append(f"{name}: raw distance {value}")
            if calibrated is not None and not (math.isfinite(calibrated) and calibrated > 0):
                sanity_failures.append(f"{name}: calibrated distance {calibrated}")

        # QUALITATIVE: for well separated, non-overlapping boxes on the
        # ground, the one whose bottom edge is lower should be nearer.
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                di, dj = distances[i], distances[j]
                if di is None or dj is None:
                    continue
                if depth_roi._clamp_box(a, image.width, image.height) is None:
                    continue
                overlap = not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])
                if overlap or abs(a[3] - b[3]) < 0.15 * image.height:
                    continue
                ordering["pairs"] += 1
                ordering["agree"] += (a[3] > b[3]) == (di < dj)

        # QUALITATIVE: darker frame (dusk) should not move the estimate much.
        if index < args.lighting and boxes:
            dark = ImageEnhance.Brightness(image).enhance(0.45)
            dark_map, _ = depth.predict(dark)
            for i, b in enumerate(boxes):
                base = distances[i]
                other = depth_roi.object_distance(dark_map, b, boxes[:i] + boxes[i + 1:])
                if base and other:
                    lighting_rel.append(abs(other - base) / base)

    totals = stages["depth_total_ms"]
    quarter = max(1, len(totals) // 4)
    report = {
        "mode": "benchmark",
        "images": len(names),
        "device": depth.device,
        "dtype": str(depth.dtype),
        "model_load_ms": round(load_ms, 1),
        "latency_ms": {
            key: {"mean": round(statistics.fmean(v), 2), "median": percentile(v, 50),
                  "p95": percentile(v, 95)}
            for key, v in stages.items() if v
        },
        "slowdown_last_vs_first_quarter": round(
            statistics.median(totals[-quarter:]) / statistics.median(totals[:quarter]), 3),
        "memory": {
            "rss_start_mb": round(rss_start / 2 ** 20, 1),
            "rss_end_mb": round(process.memory_info().rss / 2 ** 20, 1),
            "gpu_peak_allocated_mb": round(torch.cuda.max_memory_allocated() / 2 ** 20, 1) if cuda else None,
            "gpu_peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2 ** 20, 1) if cuda else None,
        },
        "sanity_failures": sanity_failures[:20],
        "qualitative_lower_box_is_nearer_pct": round(100 * ordering["agree"] / ordering["pairs"], 1)
        if ordering["pairs"] else None,
        "qualitative_pairs": ordering["pairs"],
        "qualitative_dark_frame_rel_change_median_pct": round(100 * statistics.median(lighting_rel), 1)
        if lighting_rel else None,
    }
    finish(report, args)


def finish(report, args):
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    out = Path(args.output) if args.output else RESULTS / f"depth_{report['mode']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", "utf-8")
    print(f"saved {out}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    measured = sub.add_parser("measured")
    measured.add_argument("--target-class", default="chair")
    measured.add_argument("--sweep", action="store_true")
    bench = sub.add_parser("benchmark")
    bench.add_argument("--images", help="folder with the manifest images (default: ROD test split)")
    bench.add_argument("--limit", type=int, default=100)
    bench.add_argument("--warmup", type=int, default=3)
    bench.add_argument("--lighting", type=int, default=30, help="images also run darkened")
    for p in (measured, bench):
        p.add_argument("--output")
    args = parser.parse_args()
    (run_measured if args.mode == "measured" else run_benchmark)(args)


if __name__ == "__main__":
    main()
