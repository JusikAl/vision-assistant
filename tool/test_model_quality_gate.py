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


# ---------------------------------------------------------------- threshold tuning

def test_f2_counts_recall_four_times_as_much():
    assert gate.f2(8, 2, 2) == 40 / 50
    # Same errors, but missing objects costs more than false alarms.
    assert gate.f2(8, 0, 4) < gate.f2(8, 4, 0)
    assert gate.f2(0, 0, 0) is None


def test_match_is_score_ordered_one_to_one_within_class():
    person, car = gate.CLASS_NAMES.index("Person"), gate.CLASS_NAMES.index("Car")
    truth = [(person, [0, 0, 10, 10])]
    predictions = [
        (0.9, person, [0, 0, 10, 10]),   # true positive
        (0.8, person, [0, 0, 10, 10]),   # duplicate: the object is already matched
        (0.7, car, [0, 0, 10, 10]),      # wrong class
        (0.6, person, [20, 20, 30, 30]),  # no overlap
    ]
    assert gate.match(predictions, truth) == [
        (0.9, person, True), (0.8, person, False), (0.7, car, False), (0.6, person, False)]


def test_matching_once_equals_rematching_at_every_threshold():
    import random

    rng = random.Random(7)

    def jitter(box):
        return [v + rng.uniform(-3, 3) for v in box]

    for _ in range(300):
        truth = []
        for _ in range(rng.randrange(5)):
            x, y = rng.uniform(0, 80), rng.uniform(0, 80)
            truth.append((rng.randrange(3), [x, y, x + rng.uniform(5, 20), y + rng.uniform(5, 20)]))
        predictions = []
        for _ in range(rng.randrange(8)):
            cls, box = rng.choice(truth) if truth and rng.random() < 0.7 else (rng.randrange(3), [0, 0, 9, 9])
            predictions.append((round(rng.uniform(0.1, 0.95), 3), cls if rng.random() < 0.9 else 2 - cls,
                                jitter(box)))
        predictions.sort(key=lambda p: -p[0])
        once = gate.match(predictions, truth)
        for threshold in gate.SWEEP:
            again = gate.match([p for p in predictions if p[0] >= threshold], truth)
            assert again == [m for m in once if m[0] >= threshold]


def test_metrics_at_threshold():
    scored = [(0.9, True), (0.7, True), (0.5, False), (0.3, True), (0.2, False)]
    row = gate.metrics_at(scored, gt=4, threshold=0.5)
    assert (row["tp"], row["fp"], row["fn"]) == (2, 1, 2)
    assert row["recall"] == 0.5 and row["precision"] == 0.6667
    assert gate.metrics_at(scored, gt=4, threshold=0.2)["tp"] == 3
    assert gate.metrics_at([], gt=0, threshold=0.5)["f2"] is None


def test_recommend_prefers_higher_threshold_on_tie_and_respects_precision():
    curve = [
        {"threshold": 0.2, "f2": 0.8, "precision": 0.4},
        {"threshold": 0.3, "f2": 0.8, "precision": 0.6},
        {"threshold": 0.4, "f2": 0.7, "precision": 0.9},
        {"threshold": 0.5, "f2": None, "precision": None},
    ]
    assert gate.recommend(curve)["threshold"] == 0.3
    assert gate.recommend(curve, min_precision=0.8)["threshold"] == 0.4
    assert gate.recommend(curve, min_precision=0.95) is None


def test_app_thresholds_come_from_safety_rules():
    rules = gate.app_thresholds()
    assert rules["Person"] == 0.25 and rules["Guard rail"] == 0.35 and rules["Dog"] == 0.6
    assert rules["Bike"] == 0.55  # the _Rule default
    assert rules["Teraffic Barrel"] == 0.55  # the model's spelling of "traffic barrel"
    for context in ("Road", "Building", "Traffic sign", "Pedestrian crosswalk"):
        assert context not in rules
    assert len(rules) == 21 and set(rules) <= set(gate.CLASS_NAMES)


def test_tune_report_flags_low_support_and_lower_decode():
    report = gate.tune_report(
        per_class={"Person": [(0.9, True)] * 20 + [(0.15, True)] * 10 + [(0.12, False)],
                   "Car": [(0.8, True), (0.6, False)]},
        gt_count={"Person": 30, "Car": 1},
        rules={"Person": 0.6, "Car": 0.55, "Bus": 0.55},
    )
    person, car, bus = report["Person"], report["Car"], report["Bus"]
    assert person["current"]["recall"] == 0.6667 and not person["low_support"]
    assert person["recommended"]["threshold"] == 0.15
    assert person["needs_lower_decode_threshold"]
    # 0.65 and 0.70 both drop the false alarm; the tie goes to the higher one.
    assert car["low_support"] and car["recommended"]["threshold"] == 0.7
    assert bus["gt"] == 0 and bus["recommended"] is None
    assert [row["threshold"] for row in person["curve"]] == list(gate.SWEEP)


def test_decode_floor_keeps_low_scores_only_when_asked():
    import numpy as np

    channels = 4 + len(gate.CLASS_NAMES)
    output = np.zeros((1, channels, 2100), dtype=np.float32)
    output[0, :4, 0] = [0.5, 0.5, 0.25, 0.5]
    output[0, 4 + gate.CLASS_NAMES.index("Person"), 0] = 0.2
    assert gate.decode(output, 1, 0, 0, 320, 320) == []
    assert len(gate.decode(output, 1, 0, 0, 320, 320, confidence_floor=0.1)) == 1


def test_gate_and_tuning_count_the_same_matches(monkeypatch, tmp_path):
    from types import SimpleNamespace

    person = gate.CLASS_NAMES.index("Person")
    floors = []

    def fake_run(args, confidence_floor=gate.CONFIDENCE):
        floors.append(confidence_floor)
        yield [(0.9, person, True), (0.3, person, False)], [person, person]
        yield [(0.15, person, True)], [person]

    model = tmp_path / "model.tflite"
    model.write_bytes(b"model")
    monkeypatch.setattr(gate, "run_model", fake_run)
    args = SimpleNamespace(model=model, split="valid", all_images=True, min_precision=0.0)
    current = gate.evaluate(args)
    assert current["classes"]["Person"] == {"gt": 3, "tp": 2, "fp": 1, "recall": 0.6667, "precision": 0.6667}
    tuned = gate.tune(args)
    assert floors[1] < min(gate.SWEEP)
    entry = tuned["classes"]["Person"]
    assert entry["gt"] == 3 and entry["current"]["tp"] == 1
    assert tuned["images"] == 2 and tuned["subset"] == "all"
