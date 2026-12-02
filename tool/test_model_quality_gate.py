"""Unit tests for the regression decision (no model or dataset needed)."""
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_quality_gate as gate  # noqa: E402

BASELINE = json.loads((Path(__file__).resolve().parent / "quality" / "baseline.json").read_text("utf-8"))


def degraded(name, recall):
    current = copy.deepcopy(BASELINE)
    entry = current["classes"][name]
    entry["recall"] = recall
    entry["tp"] = round(recall * entry["gt"])
    return current


def test_identical_metrics_pass():
    assert gate.compare(BASELINE, BASELINE) == []


def test_person_recall_drop_fails_with_tight_tolerance():
    person = BASELINE["classes"]["Person"]["recall"]
    failures = gate.compare(degraded("Person", person - 0.05), BASELINE)
    assert any(f.startswith("Person") for f in failures)


def test_small_noise_on_critical_class_passes():
    person = BASELINE["classes"]["Person"]["recall"]
    assert gate.compare(degraded("Person", person - 0.02), BASELINE) == []


def test_overall_recall_drop_fails():
    current = copy.deepcopy(BASELINE)
    current["overall"]["recall"] -= 0.05
    assert any(f.startswith("overall") for f in gate.compare(current, BASELINE))


def test_rare_classes_are_not_gated():
    rare = next(n for n, c in BASELINE["classes"].items()
                if c["gt"] < gate.MIN_GT_FOR_CLASS_GATE and c["recall"])
    assert gate.compare(degraded(rare, 0.0), BASELINE) == []


def test_decode_matches_app_geometry():
    import numpy as np

    channels = 4 + len(gate.CLASS_NAMES)
    output = np.zeros((1, channels, 2100), dtype=np.float32)
    # One Person box centred in the 320 input, normalised coordinates.
    output[0, :4, 0] = [0.5, 0.5, 0.25, 0.5]
    output[0, 4 + gate.CLASS_NAMES.index("Person"), 0] = 0.9
    output[0, :4, 1] = [0.5, 0.5, 0.25, 0.5]  # duplicate -> removed by NMS
    output[0, 4 + gate.CLASS_NAMES.index("Person"), 1] = 0.8
    # 640x480 image letterboxed into 320: scale 0.5, pad_top 40.
    detections = gate.decode(output, 0.5, 0, 40, 640, 480)
    assert len(detections) == 1
    score, cls, box = detections[0]
    assert gate.CLASS_NAMES[cls] == "Person" and abs(score - 0.9) < 1e-6
    assert [round(v) for v in box] == [240, 80, 400, 400]
