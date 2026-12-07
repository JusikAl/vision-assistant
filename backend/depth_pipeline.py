"""Depth off the YOLO path (DEPTH_ASYNC=true): a latest-only depth worker.

Sync mode (default) runs YOLO and then depth for every frame, so every
reply waits for both. In async mode each WebSocket connection gets one
`AsyncDepthWorker`:

* YOLO replies immediately; the frame is then *offered* to the worker.
* The worker holds at most one pending frame. A newer frame replaces an
  older one that has not started yet (counted as dropped), so no queue can
  grow, whatever the camera FPS and the depth latency.
* A depth result is tied to the frame it was computed on (`frame_id`,
  receive time) and to that frame's YOLO boxes.
* `attach()` copies a distance to a detection of a *later* frame only when
  the result is fresh (`max_age_ms`) and the detection matches a box of
  the depth frame one-to-one: same class and IoU >= `min_iou`. Anything
  else gets no distance. `distance_age_ms` says how old the depth is.
* The whole frame must still show the same scene: a 16x16 normalised
  grayscale thumbnail may not differ by more than `MAX_SCENE_CHANGE`
  (consecutive frames: <= 0.067 at the 99th percentile; different scenes:
  >= 0.73 at the 5th, measured by scripts/depth_async_benchmark.py data).
  Without it, a box of the same class in the same place in an unrelated
  scene took the old distance in 9.9 % of detections.
* Depth failures are logged and counted; YOLO replies never depend on them.

Distances stay experimental (never `distance_reliable`), so the app does
not speak them or raise priority from them in either mode.
"""
import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger("uvicorn.error")

DISTANCE_FIELDS = ("raw_distance_m", "calibrated_distance_m", "distance_m")
MAX_SCENE_CHANGE = 0.35
# How many recent depth times DepthStats keeps for its median.
DEPTH_MS_KEPT = 1000


def frame_signature(image):
    """Normalised 16x16 grayscale thumbnail of a PIL image."""
    small = np.asarray(image.convert("L").resize((16, 16)), dtype=np.float32)
    return (small - small.mean()) / (small.std() + 1e-6)


def scene_change(a, b):
    if a is None or b is None:
        return None
    return float(np.abs(np.asarray(a) - np.asarray(b)).mean())


@dataclass
class DepthResult:
    frame_id: int
    received_at: float  # time.monotonic() when the frame arrived
    detections: list  # the depth frame's detections, with distance fields
    depth_ms: float = None
    signature: object = None


@dataclass
class DepthStats:
    offered: int = 0
    computed: int = 0
    dropped: int = 0
    failed: int = 0
    attached: int = 0
    stale: int = 0
    scene_changed: int = 0
    unmatched: int = 0
    max_pending: int = 0
    # Recent depth times only: a connection can last for hours.
    depth_ms: deque = field(default_factory=lambda: deque(maxlen=DEPTH_MS_KEPT))

    def snapshot(self):
        ms = sorted(self.depth_ms)
        return {
            "offered": self.offered,
            "computed": self.computed,
            "dropped": self.dropped,
            "failed": self.failed,
            "attached": self.attached,
            "stale": self.stale,
            "scene_changed": self.scene_changed,
            "unmatched": self.unmatched,
            "max_pending": self.max_pending,
            "depth_ms_median": ms[len(ms) // 2] if ms else None,
        }


def iou(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def clear_distances(detection):
    for key in DISTANCE_FIELDS:
        detection[key] = None
    detection.pop("distance_age_ms", None)
    detection.pop("distance_frame_id", None)


def attach(detections, result, now, max_age_ms=400.0, min_iou=0.5, stats=None,
           signature=None, max_scene_change=MAX_SCENE_CHANGE):
    """Give each detection the distance of its match in `result`, if any.

    Returns the detections (modified in place). Detections without a fresh,
    unambiguous match get None distances.
    """
    for detection in detections:
        clear_distances(detection)
    if result is None or not detections:
        return detections

    age_ms = (now - result.received_at) * 1000.0
    if age_ms < 0 or age_ms > max_age_ms:
        if stats is not None:
            stats.stale += len(detections)
        return detections

    change = scene_change(signature, result.signature)
    if change is not None and change > max_scene_change:
        if stats is not None:
            stats.scene_changed += len(detections)
        return detections

    candidates = []
    for i, detection in enumerate(detections):
        for j, source in enumerate(result.detections):
            if source.get("distance_m") is None:
                continue
            if str(source.get("class_name")) != str(detection.get("class_name")):
                continue
            try:
                overlap = iou(detection["bbox"], source["bbox"])
            except (KeyError, IndexError, TypeError):
                continue
            if overlap >= min_iou:
                candidates.append((overlap, i, j))

    candidates.sort(reverse=True)
    used_i, used_j = set(), set()
    for _, i, j in candidates:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        detection, source = detections[i], result.detections[j]
        for key in DISTANCE_FIELDS:
            detection[key] = source.get(key)
        if "track_id" in source:
            detection["track_id"] = source["track_id"]
        detection["distance_age_ms"] = round(age_ms, 1)
        detection["distance_frame_id"] = result.frame_id

    if stats is not None:
        stats.attached += len(used_i)
        stats.unmatched += len(detections) - len(used_i)
    return detections


class AsyncDepthWorker:
    """One per connection. `compute(image_bytes, detections)` runs in a
    thread and returns (detections_with_distances, depth_ms)."""

    def __init__(self, compute, max_age_ms=400.0, min_iou=0.5):
        self._compute = compute
        self.max_age_ms = max_age_ms
        self.min_iou = min_iou
        self.stats = DepthStats()
        self.latest = None
        self._pending = None
        self._wake = asyncio.Event()
        self._task = None
        self._closed = False

    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._run())
        return self

    def offer(self, frame_id, received_at, image_bytes, detections, signature=None):
        """Latest-only: replaces a pending frame that has not started."""
        if self._closed:
            return
        self.stats.offered += 1
        if self._pending is not None:
            self.stats.dropped += 1
        self._pending = (frame_id, received_at, image_bytes,
                         [dict(d) for d in detections], signature)
        self.stats.max_pending = max(self.stats.max_pending, 1)
        self._wake.set()

    def attach(self, detections, now=None, signature=None):
        return attach(
            detections,
            self.latest,
            time.monotonic() if now is None else now,
            self.max_age_ms,
            self.min_iou,
            self.stats,
            signature,
        )

    async def _run(self):
        while not self._closed:
            await self._wake.wait()
            self._wake.clear()
            job, self._pending = self._pending, None
            if job is None:
                continue
            frame_id, received_at, image_bytes, detections, signature = job
            try:
                detections, depth_ms = await asyncio.to_thread(
                    self._compute, image_bytes, detections
                )
            except Exception:
                self.stats.failed += 1
                logger.exception("Async depth estimation failed")
                continue
            if depth_ms is None:
                # compute() reported a depth failure; keep the old result,
                # attach() will expire it by age.
                self.stats.failed += 1
                continue
            self.stats.computed += 1
            self.stats.depth_ms.append(depth_ms)
            if self.latest is None or frame_id > self.latest.frame_id:
                self.latest = DepthResult(frame_id, received_at, detections,
                                          depth_ms, signature)

    async def close(self):
        self._closed = True
        self._wake.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, Exception):
                self._task.cancel()
