"""Detector evidence for the grounding check of scene descriptions
(assets/config/vlm_filter_rules.json, section "grounding"): the classes YOLO
finds on the very frame the VLM describes. server.py runs its loaded model
through yolo_classes(); tool/vlm_hallucination_bench.py does the same offline."""
from __future__ import annotations

# The decoder floor of the app (assets/config/safety_thresholds.json,
# decode.confidence): any box the app could see counts as evidence.
EVIDENCE_CONFIDENCE = 0.10


def class_key(name: str) -> str:
    """Model class name as the app writes it: lower case, the dataset's
    "Teraffic Barrel" spelled right."""
    name = name.strip().lower()
    return "traffic barrel" if name == "teraffic barrel" else name


def yolo_classes(model, image, *, conf: float = EVIDENCE_CONFIDENCE, imgsz: int = 640, device=None) -> set[str]:
    """Classes of every box an Ultralytics model finds at ``conf`` or above."""
    results = model.predict(source=image, conf=conf, imgsz=imgsz, device=device, max_det=100, verbose=False)
    return {class_key(result.names[int(cls)]) for result in results for cls in result.boxes.cls.tolist()}
