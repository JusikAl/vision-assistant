
import asyncio
import csv
import io
import json
import logging
import math
import os
import threading
import time

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import torch

from fastapi import (
    FastAPI,
    File,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)

from PIL import Image, UnidentifiedImageError
from ultralytics import YOLO

from depth_calibration import calibrate_distance
from depth_pipeline import AsyncDepthWorker, frame_signature
from depth_stabilizer import DepthStabilizer
from safety_service import SafetyService
from vlm_router import create_vlm_router
from vlm_service import VlmService, VlmNetworkAndBodyLimit
import vlm_evidence
from lan_discovery import start_discovery


# =====================================
# APPLICATION
# =====================================

vlm_service = VlmService()


async def start_vlm(warm_up: bool):
    """Start llama-server (VLM_ENGINE=llama) and preload Qwen in the
    background; the server is usable meanwhile."""
    started = await vlm_service.start()
    logger.info("VLM engine: %s", started)
    if not warm_up:
        return
    health = await vlm_service.health()
    if not health["vlm_available"]:
        logger.info("VLM warm-up skipped: %s is not available (%s)", health["model"], health["engine"])
        return
    result = await vlm_service.warm_up()
    logger.info("VLM warm-up: %s", result)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(load_models)
    discovery = await start_discovery(vlm_service.settings)
    app.state.lan_discovery = discovery
    warm_up = os.getenv("VLM_WARMUP", "true").strip().lower() not in ("0", "false", "no", "off")
    vlm_start = asyncio.create_task(start_vlm(warm_up))
    try:
        yield
    finally:
        vlm_start.cancel()
        await asyncio.gather(vlm_start, return_exceptions=True)
        await vlm_service.close()
        if discovery is not None:
            discovery.close()


app = FastAPI(
    title="AI Navigation Assistant",
    version="1.4.0",
    lifespan=lifespan,
)
app.include_router(create_vlm_router(vlm_service))

logger = logging.getLogger("uvicorn.error")

BASE_DIR = Path(__file__).resolve().parent


# =====================================
# CONFIGURATION
# =====================================

# YOLO11n ROD, 150 epochs, trained at 640 (see export/metadata.json).
DEFAULT_MODEL_PATH = BASE_DIR / "models" / "yolo11n_rod.pt"

MODEL_PATH = Path(
    os.getenv(
        "YOLO_MODEL",
        str(DEFAULT_MODEL_PATH),
    )
)

if not MODEL_PATH.is_absolute():
    MODEL_PATH = BASE_DIR / MODEL_PATH

MODEL_PATH = MODEL_PATH.resolve()

CONFIDENCE = float(
    os.getenv("YOLO_CONF", "0.25")
)

IMAGE_SIZE = int(
    os.getenv("YOLO_IMGSZ", "640")
)

# "auto" (default): only with CUDA. On CPU Depth Anything takes ~510 ms
# per frame (scripts/depth_offline_eval.py benchmark) and every YOLO reply
# would wait for it, while the app does not speak these distances anyway.
# DEPTH_ENABLED=true forces it on CPU too, false turns it off.
_depth_setting = os.getenv("DEPTH_ENABLED", "auto").lower()
DEPTH_ENABLED = (
    torch.cuda.is_available()
    if _depth_setting == "auto"
    else _depth_setting in ("true", "1", "yes")
)

DEPTH_SMOOTHING = (
    os.getenv("DEPTH_SMOOTHING", "true").lower()
    in ("true", "1", "yes")
)

# Depth off the YOLO path for WebSocket clients (see depth_pipeline.py).
# Measured with scripts/depth_async_benchmark.py at the app's 100 ms frame
# interval: reply p50 66 -> 20 ms, distances on 99 % of detections of a
# moving sequence, 0 % attached across unrelated scenes, queue <= 1.
# DEPTH_ASYNC=false restores YOLO + depth in every reply.
DEPTH_ASYNC = (
    os.getenv("DEPTH_ASYNC", "true").lower()
    in ("true", "1", "yes")
)
# A depth result older than this is not attached to newer frames.
DEPTH_MAX_AGE_MS = float(os.getenv("DEPTH_MAX_AGE_MS", "400"))

SAFETY_ENABLED = (
    os.getenv("SAFETY_ENABLED", "true").lower()
    in ("true", "1", "yes")
)

SAFETY_MIN_CONF = float(
    os.getenv("SAFETY_MIN_CONF", "0.50")
)

# Phone JPEG frames are ~50-300 KB; anything far larger is a bug or abuse.
MAX_FRAME_BYTES = int(
    os.getenv("DETECT_MAX_IMAGE_BYTES", str(4 * 1024 * 1024))
)
# Unexpected per-frame errors in a row before a WebSocket closes with 1011.
MAX_FRAME_FAILURES = 5

# Trusted LAN + pairing token for every route; request bodies of /vlm/ and
# /detect are capped before multipart parsing.
app.add_middleware(
    VlmNetworkAndBodyLimit,
    settings=vlm_service.settings,
    # /detect multipart is capped before parsing, like /vlm/.
    extra_limits={"/detect": MAX_FRAME_BYTES + 65536},
)

DEVICE = (
    0 if torch.cuda.is_available()
    else "cpu"
)


# =====================================
# OPTIONAL LEGACY DEPTH CSV
# =====================================

DEPTH_TEST_CSV = os.getenv(
    "DEPTH_TEST_CSV", ""
).strip()

DEPTH_TEST_MODE = os.getenv(
    "DEPTH_TEST_MODE", "unspecified"
)

DEPTH_TEST_CLASS = os.getenv(
    "DEPTH_TEST_CLASS", ""
).strip()

DEPTH_TEST_DISTANCE_M = os.getenv(
    "DEPTH_TEST_DISTANCE_M", ""
).strip()

csv_lock = threading.Lock()

CSV_FIELDS = [
    "timestamp_utc",
    "mode",
    "actual_distance_m",
    "class_name",
    "confidence",
    "bbox",
    "raw_distance_m",
    "calibrated_distance_m",
    "stabilized_distance_m",
    "yolo_ms",
    "depth_ms",
    "processing_ms",
]


def get_experiment_path():
    if not DEPTH_TEST_CSV:
        return None

    path = Path(DEPTH_TEST_CSV)

    if not path.is_absolute():
        path = BASE_DIR / path

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    return path


EXPERIMENT_PATH = get_experiment_path()


def get_ground_truth_distance():
    try:
        value = float(DEPTH_TEST_DISTANCE_M)

        if math.isfinite(value) and value > 0:
            return value
    except (ValueError, TypeError):
        pass

    return None


def record_experiment(result):
    if EXPERIMENT_PATH is None:
        return

    rows = []

    for detection in result["detections"]:
        if (
            DEPTH_TEST_CLASS
            and detection["class_name"] != DEPTH_TEST_CLASS
        ):
            continue

        rows.append({
            "timestamp_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "mode": DEPTH_TEST_MODE,
            "actual_distance_m": get_ground_truth_distance(),
            "class_name": detection["class_name"],
            "confidence": detection["confidence"],
            "bbox": json.dumps(detection["bbox"]),
            "raw_distance_m": detection.get(
                "raw_distance_m"
            ),
            "calibrated_distance_m": detection.get(
                "calibrated_distance_m"
            ),
            "stabilized_distance_m": detection.get(
                "distance_m"
            ),
            "yolo_ms": result.get("yolo_ms"),
            "depth_ms": result.get("depth_ms"),
            "processing_ms": result.get("processing_ms"),
        })

    if not rows:
        return

    try:
        with csv_lock:
            exists = (
                EXPERIMENT_PATH.exists()
                and EXPERIMENT_PATH.stat().st_size > 0
            )

            with EXPERIMENT_PATH.open(
                "a",
                newline="",
                encoding="utf-8",
            ) as file:
                writer = csv.DictWriter(
                    file,
                    fieldnames=CSV_FIELDS,
                )

                if not exists:
                    writer.writeheader()

                writer.writerows(rows)

    except OSError:
        logger.exception(
            "Could not write experiment CSV"
        )


# =====================================
# LOAD MODELS
# =====================================

# Loaded by the app lifespan (load_models), not at import: importing this
# module stays cheap, and a missing model fails the server start with a clear
# message instead of an import-time traceback.
model = None
depth_service = None
DEPTH_MODEL_ID = None


def load_models():
    """Load YOLO (and Depth when enabled) once. Idempotent."""
    global model, depth_service, DEPTH_MODEL_ID
    if model is not None:
        return
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(
            f"YOLO model not found: {MODEL_PATH}"
        )
    logger.info(
        "Loading YOLO: %s",
        MODEL_PATH,
    )
    model = YOLO(str(MODEL_PATH))
    logger.info(
        "YOLO classes: %s",
        len(model.names),
    )
    if DEPTH_ENABLED and depth_service is None:
        # Keep the optional Depth mode independent of the on-demand VLM route.
        from depth_service import DepthService, DEPTH_MODEL_ID as depth_model_id
        depth_service = DepthService()
        DEPTH_MODEL_ID = depth_model_id
    if os.getenv("YOLO_WARMUP", "true").strip().lower() not in (
        "0", "false", "no", "off"
    ):
        warm_up_models()


def warm_up_models():
    """One blank frame through YOLO (and depth) at startup.

    The first inference pays for CUDA kernels, cuDNN autotuning and model
    fusing - seconds, not milliseconds. Without this the phone's first frame
    waits for it, close to the app's first-reply timeout. Failures only log:
    the server works without the warm-up, just slower once.
    """
    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE))
    for name, run in (
        ("yolo", lambda: run_yolo(image)),
        ("depth", lambda: depth_service.predict(image) if depth_service else None),
    ):
        started = time.perf_counter()
        try:
            run()
        except Exception:
            logger.exception("Warm-up of %s failed", name)
            continue
        logger.info(
            "Warm-up %s: %.0f ms", name, (time.perf_counter() - started) * 1000
        )


safety_service = SafetyService(
    min_confidence=SAFETY_MIN_CONF,
    center_left=0.35,
    center_right=0.65,
    include_low_priority=True,
)


inference_lock = asyncio.Lock()
# Serialises async depth jobs of all connections (one model, one GPU).
depth_lock = threading.Lock()


# =====================================
# HELPERS
# =====================================

def valid_distance(value):
    if value is None:
        return None

    try:
        value = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(value):
        return None

    if value <= 0:
        return None

    return value


# =====================================
# YOLO + DEPTH INFERENCE
# =====================================

def decode_image(image_bytes: bytes):
    with Image.open(io.BytesIO(image_bytes)) as opened:
        return opened.convert("RGB")


async def vlm_frame_evidence(jpeg: bytes):
    """Classes YOLO finds on the frame the VLM describes (grounding check,
    vlm_service.VlmService); None until the model is loaded."""
    if model is None:
        return None
    image = await asyncio.to_thread(decode_image, jpeg)
    async with inference_lock:
        return await asyncio.to_thread(
            vlm_evidence.yolo_classes,
            model,
            image,
            imgsz=IMAGE_SIZE,
            device=DEVICE,
        )


vlm_service.evidence = vlm_frame_evidence


def run_yolo(image):

    started = time.perf_counter()

    results = model.predict(
        source=image,
        conf=CONFIDENCE,
        imgsz=IMAGE_SIZE,
        device=DEVICE,
        max_det=100,
        verbose=False,
    )

    if torch.cuda.is_available():
        torch.cuda.synchronize()

    yolo_ms = round(
        (time.perf_counter() - started) * 1000,
        2,
    )

    detections = []

    for result in results:
        for box in result.boxes:
            class_id = int(box.cls[0])

            detections.append({
                "class_name": result.names[class_id],
                "confidence": round(
                    float(box.conf[0]),
                    3,
                ),
                "bbox": [
                    round(float(v), 2)
                    for v in box.xyxy[0].tolist()
                ],
            })

    return detections, yolo_ms


def add_depth(image, detections):
    """Fill raw/calibrated/distance fields; returns depth_ms or None."""
    # ---------- DEPTH ----------
    # Distances are experimental: they are not marked distance_reliable,
    # so the app never speaks them or raises priority from them.

    depth_ms = None
    depth_map = None

    if depth_service is not None:
        try:
            depth_map, depth_ms = (
                depth_service.predict(image)
            )
        except Exception:
            # Depth is optional: a failure (e.g. CUDA out of memory) must
            # not cost the user the YOLO result of this frame.
            logger.exception("Depth estimation failed")
            depth_map = None

    if depth_map is not None:
        boxes = [d["bbox"] for d in detections]

        for index, detection in enumerate(detections):
            raw_distance = valid_distance(
                depth_service.object_distance(
                    depth_map,
                    detection["bbox"],
                    boxes[:index] + boxes[index + 1:],
                )
            )

            calibrated = None

            if raw_distance is not None:
                calibrated = valid_distance(
                    calibrate_distance(
                        raw_distance, DEPTH_MODEL_ID
                    )
                )

            detection["raw_distance_m"] = (
                round(raw_distance, 3)
                if raw_distance is not None
                else None
            )

            detection["calibrated_distance_m"] = (
                round(calibrated, 3)
                if calibrated is not None
                else None
            )

            detection["distance_m"] = (
                round(calibrated, 2)
                if calibrated is not None
                else None
            )

    else:
        for detection in detections:
            detection["raw_distance_m"] = None
            detection["calibrated_distance_m"] = None
            detection["distance_m"] = None

    return depth_ms


def predict_image(image_bytes: bytes, with_depth: bool = True) -> dict:
    image = decode_image(image_bytes)
    detections, yolo_ms = run_yolo(image)
    signature = None
    if with_depth:
        depth_ms = add_depth(image, detections)
    else:
        depth_ms = None
        signature = frame_signature(image)
        for detection in detections:
            detection["raw_distance_m"] = None
            detection["calibrated_distance_m"] = None
            detection["distance_m"] = None

    return {
        "detections": detections,
        "image_width": image.width,
        "image_height": image.height,
        "inference_ms": yolo_ms,
        "yolo_ms": yolo_ms,
        "depth_ms": depth_ms,
        "depth_enabled": (
            depth_service is not None
        ),
        "depth_smoothing": False,
        "processing_device": str(DEVICE),
        "_signature": signature,
    }


# =====================================
# ASYNC ANALYSIS
# =====================================

async def analyze(
    image_bytes: bytes,
    stabilizer=None,
    depth_worker=None,
    frame_id=0,
    with_safety=True,
) -> dict:
    started = time.perf_counter()
    received_at = time.monotonic()

    async with inference_lock:
        result = await asyncio.to_thread(
            predict_image,
            image_bytes,
            depth_worker is None,
        )
    signature = result.pop("_signature", None)

    if depth_worker is not None:
        # ---------- ASYNC DEPTH ----------
        # Distances come from an earlier frame only when it is fresh and
        # the boxes match; this frame goes to the depth worker afterwards.
        depth_worker.attach(
            result["detections"], time.monotonic(), signature
        )
        depth_worker.offer(
            frame_id,
            received_at,
            image_bytes,
            result["detections"],
            signature,
        )
        latest = depth_worker.latest
        result["depth_ms"] = latest.depth_ms if latest else None
        result["depth_async"] = True
        result["depth_smoothing"] = stabilizer is not None

    # ---------- DEPTH STABILIZATION ----------

    elif (
        stabilizer is not None
        and depth_service is not None
    ):
        result["detections"] = stabilizer.update(
            result["detections"]
        )

        result["depth_smoothing"] = True

    # ---------- SAFETY ----------
    # Uses YOLO classes, bounding boxes
    # and confidence ONLY.

    # The app builds its own warnings from the detections (one policy in
    # both modes) and ignores these, so the live WebSocket skips them.
    if SAFETY_ENABLED and with_safety:
        result["safety_alerts"] = (
            safety_service.evaluate(
                detections=result["detections"],
                image_width=result["image_width"],
                image_height=result["image_height"],
            )
        )
    else:
        result["safety_alerts"] = []

    result["processing_ms"] = round(
        (time.perf_counter() - started) * 1000,
        2,
    )

    record_experiment(result)

    return result


def make_depth_worker(stabilizer=None):
    """Worker for one connection; its compute runs in a worker thread."""

    def compute(image_bytes, detections):
        with depth_lock:
            depth_ms = add_depth(decode_image(image_bytes), detections)
        if depth_ms is not None and stabilizer is not None:
            detections = stabilizer.update(detections)
        return detections, depth_ms

    return AsyncDepthWorker(
        compute, max_age_ms=DEPTH_MAX_AGE_MS
    ).start()


# =====================================
# HEALTH CHECK
# =====================================

@app.get("/health")
async def health():
    return {
        **await vlm_service.health(),
        "status": "ok",
        "device": str(DEVICE),
        "gpu": (
            torch.cuda.get_device_name(0)
            if torch.cuda.is_available()
            else None
        ),
        "detection_model": MODEL_PATH.name,
        "classes_count": len(model.names),
        "classes": model.names,
        "confidence": CONFIDENCE,
        "image_size": IMAGE_SIZE,
        "depth_enabled": (
            depth_service is not None
        ),
        "depth_model": (
            DEPTH_MODEL_ID
            if depth_service is not None
            else None
        ),
        "depth_smoothing": DEPTH_SMOOTHING,
        "depth_async": DEPTH_ASYNC,
        "safety_enabled": SAFETY_ENABLED,
        "safety_min_confidence": SAFETY_MIN_CONF,
        "max_frame_bytes": MAX_FRAME_BYTES,
        "tls": bool(os.getenv("VLM_TLS_SHA256")),
        "experiment": {
            "enabled": EXPERIMENT_PATH is not None,
            # File name only: /health is reachable from the LAN and must
            # not reveal the server's directory layout.
            "csv": (
                EXPERIMENT_PATH.name
                if EXPERIMENT_PATH
                else None
            ),
        },
    }


# =====================================
# HTTP DETECTION
# =====================================

@app.post("/detect")
async def detect(
    file: UploadFile = File(...)
):
    if file.size is not None and file.size > MAX_FRAME_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Image too large",
        )

    image_bytes = await file.read(MAX_FRAME_BYTES + 1)

    if len(image_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Image too large",
        )

    if not image_bytes:
        raise HTTPException(
            status_code=400,
            detail="Empty image",
        )

    try:
        return await analyze(image_bytes)

    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid image",
        ) from exc


# =====================================
# WEBSOCKET LIVE DETECTION
# =====================================

@app.websocket("/ws/detect")
async def live_detect(
    websocket: WebSocket
):
    await websocket.accept()

    logger.info(
        "WebSocket client connected"
    )

    stabilizer = (
        DepthStabilizer()
        if (
            DEPTH_SMOOTHING
            and depth_service is not None
        )
        else None
    )

    depth_worker = (
        make_depth_worker(stabilizer)
        if DEPTH_ASYNC and depth_service is not None
        else None
    )
    frame_id = 0
    failures = 0  # unexpected errors in a row

    try:
        while True:
            image_bytes = (
                await websocket.receive_bytes()
            )
            frame_id += 1

            if len(image_bytes) > MAX_FRAME_BYTES:
                # The client waits for one reply per frame, so close
                # explicitly (1009 = message too big) instead of dropping
                # it silently; the app then falls back to offline mode.
                logger.warning(
                    "Rejected %d-byte frame (limit %d)",
                    len(image_bytes),
                    MAX_FRAME_BYTES,
                )
                await websocket.close(code=1009)
                return

            try:
                result = await analyze(
                    image_bytes,
                    stabilizer=stabilizer,
                    depth_worker=depth_worker,
                    frame_id=frame_id,
                    with_safety=False,
                )
                failures = 0
            except (
                UnidentifiedImageError,
                OSError,
                ValueError,
            ):
                # One broken JPEG must not end the session: the app waits
                # for one reply per frame, so answer with an error and go on.
                logger.warning("Rejected invalid frame %d", frame_id)
                result = {"error": "invalid_image", "frame_id": frame_id}
            except Exception:
                failures += 1
                logger.exception("Frame %d failed", frame_id)
                if failures >= MAX_FRAME_FAILURES:
                    raise
                result = {"error": "frame_failed", "frame_id": frame_id}

            await websocket.send_text(
                json.dumps(
                    result,
                    separators=(",", ":"),
                )
            )

    except WebSocketDisconnect:
        logger.info(
            "Detection client disconnected"
        )

    except Exception:
        logger.exception(
            "WebSocket detection failed"
        )

        try:
            await websocket.close(code=1011)
        except RuntimeError:
            pass

    finally:
        if depth_worker is not None:
            await depth_worker.close()
            logger.info(
                "Async depth stats: %s",
                depth_worker.stats.snapshot(),
            )
