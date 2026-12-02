
import logging
import os
import time

import torch

import depth_roi

from transformers import (
    AutoImageProcessor,
    AutoModelForDepthEstimation,
)

logger = logging.getLogger("uvicorn.error")

# Indoor Small by default: on every measured set (NYUv2 Kinect, DIODE laser
# indoor and outdoor, phone tape) it beat the Outdoor model in the 0-5 m
# range that matters for walking, at the same cost (24.8 M params, ~31 ms,
# 234 MB peak on an RTX 3050). See scripts/depth_research.py.
DEPTH_MODEL_ID = os.getenv(
    "DEPTH_MODEL",
    "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf",
)


class DepthService:
    def __init__(self):
        self.device = (
            "cuda" if torch.cuda.is_available() else "cpu"
        )

        self.dtype = (
            torch.float16
            if self.device == "cuda"
            else torch.float32
        )

        logger.info(
            "Loading Depth model: %s",
            DEPTH_MODEL_ID,
        )

        logger.info(
            "Depth device=%s, dtype=%s",
            self.device,
            self.dtype,
        )

        # The fast (torchvision) processor gives the same depth map as the
        # PIL one (median difference 0.00 %, max 0.15 % on the benchmark
        # frames) in a third of the time: ~8 ms instead of ~26 ms.
        # DEPTH_FAST_PROCESSOR=false restores the PIL path.
        self.processor = AutoImageProcessor.from_pretrained(
            DEPTH_MODEL_ID,
            use_fast=os.getenv(
                "DEPTH_FAST_PROCESSOR", "true"
            ).lower() not in ("0", "false", "no"),
        )

        self.model = (
            AutoModelForDepthEstimation.from_pretrained(
                DEPTH_MODEL_ID
            )
            .to(device=self.device, dtype=self.dtype)
            .eval()
        )

        # Per-stage times of the last predict() call, in milliseconds.
        self.last_timings = {}

        logger.info("Depth model loaded")

    @torch.inference_mode()
    def predict(self, image):
        started = time.perf_counter()

        inputs = self.processor(
            images=image,
            return_tensors="pt",
        ).to(self.device)

        inputs["pixel_values"] = inputs[
            "pixel_values"
        ].to(dtype=self.dtype)

        self._sync()
        preprocessed = time.perf_counter()

        outputs = self.model(**inputs)

        self._sync()
        inferred = time.perf_counter()

        processed = (
            self.processor.post_process_depth_estimation(
                outputs,
                target_sizes=[
                    (image.height, image.width)
                ],
            )
        )

        depth_map = (
            processed[0]["predicted_depth"]
            .float()
            .cpu()
            .numpy()
        )

        finished = time.perf_counter()

        def ms(a, b):
            return round((b - a) * 1000, 2)

        self.last_timings = {
            "preprocess_ms": ms(started, preprocessed),
            "inference_ms": ms(preprocessed, inferred),
            "postprocess_ms": ms(inferred, finished),
        }

        depth_ms = ms(started, finished)

        return depth_map, depth_ms

    def _sync(self):
        if self.device == "cuda":
            torch.cuda.synchronize()

    @staticmethod
    def object_distance(depth_map, bbox, other_boxes=()):
        return depth_roi.object_distance(
            depth_map, bbox, other_boxes
        )
