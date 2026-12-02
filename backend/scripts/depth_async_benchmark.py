"""Sync vs async depth on the real server pipeline (no phone, no network).

Simulates the app's stop-and-wait client: it sends the next frame only
after the previous reply, and no sooner than --interval-ms after the
previous send (the app uses 100 ms in LAN mode; 0 = as fast as possible).

  sequence  consecutive frames of a measured session (like a video):
            distances should be attached from recent depth results.
  shuffled  unrelated street images (fixed-seed shuffle): a distance
            from another scene must never be attached.

Usage (from backend/):
  python scripts/depth_async_benchmark.py --interval-ms 100
"""
import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("DEPTH_ENABLED", "true")

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import server  # noqa: E402
from depth_stabilizer import DepthStabilizer  # noqa: E402

ROD = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
       "/versions/4/ROD-Dataset/dataset/test/images")
MANIFEST = BACKEND.parent / "tool" / "quality" / "manifest.txt"


def frames(kind, limit):
    if kind == "sequence":
        session = sorted((BACKEND / "experiments/depth_benchmark/da2").iterdir())[-1]
        paths = sorted((session / "frames").glob("*.jpg"))
        paths = (paths * (limit // len(paths) + 1))[:limit]
    else:
        # The manifest holds every 5th frame of street videos; shuffle with
        # a fixed seed so consecutive requests show different scenes.
        names = [n for n in MANIFEST.read_text().split() if n][:limit]
        random.Random(0).shuffle(names)
        paths = [ROD / n for n in names]
    return [p.read_bytes() for p in paths]


def pct(values, q):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q / 100 * len(values)))], 1) if values else None


async def run(mode, data, interval_ms):
    stabilizer = DepthStabilizer()
    worker = server.make_depth_worker(stabilizer) if mode == "async" else None
    latencies, yolo_ms, ages = [], [], []
    detections = with_distance = 0
    started = time.perf_counter()
    for frame_id, image_bytes in enumerate(data, 1):
        sent = time.perf_counter()
        result = await server.analyze(image_bytes, stabilizer=stabilizer,
                                      depth_worker=worker, frame_id=frame_id)
        latencies.append((time.perf_counter() - sent) * 1000)
        yolo_ms.append(result["yolo_ms"])
        for d in result["detections"]:
            detections += 1
            if d.get("distance_m") is not None:
                with_distance += 1
                if "distance_age_ms" in d:
                    ages.append(d["distance_age_ms"])
        wait = interval_ms / 1000 - (time.perf_counter() - sent)
        if wait > 0:
            await asyncio.sleep(wait)
    elapsed = time.perf_counter() - started
    stats = None
    if worker is not None:
        await worker.close()
        stats = worker.stats.snapshot()
    warm = latencies[5:]
    return {
        "frames": len(data),
        "fps": round(len(data) / elapsed, 2),
        "reply_latency_ms": {"p50": pct(warm, 50), "p95": pct(warm, 95), "max": round(max(warm), 1)},
        "yolo_ms_p50": pct(yolo_ms[5:], 50),
        "detections": detections,
        "with_distance_pct": round(100 * with_distance / detections, 1) if detections else None,
        "distance_age_ms": {"p50": pct(ages, 50), "p95": pct(ages, 95), "max": max(ages) if ages else None},
        "worker": stats,
    }


async def main(args):
    report = {"interval_ms": args.interval_ms, "device": str(server.DEVICE),
              "depth_model": server.DEPTH_MODEL_ID if server.depth_service else None,
              "max_age_ms": server.DEPTH_MAX_AGE_MS}
    for kind in ("sequence", "shuffled"):
        data = frames(kind, args.limit)
        await server.analyze(data[0])  # warm-up
        for mode in ("sync", "async"):
            report[f"{kind}/{mode}"] = await run(mode, data, args.interval_ms)
            print(kind, mode, json.dumps(report[f"{kind}/{mode}"]), file=sys.stderr)
    out = Path(args.output or BACKEND / "experiments/results" / f"depth_async_{args.interval_ms}ms.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interval-ms", type=float, default=100)
    parser.add_argument("--limit", type=int, default=150)
    parser.add_argument("--output")
    asyncio.run(main(parser.parse_args()))
