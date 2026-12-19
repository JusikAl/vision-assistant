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


def test_decode_takes_the_side_from_the_output():
    import numpy as np

    assert gate.side_for_anchors(2100) == 320 and gate.side_for_anchors(3549) == 416
    channels = 4 + len(gate.CLASS_NAMES)
    output = np.zeros((1, channels, 3549), dtype=np.float32)
    output[0, :4, 0] = [0.5, 0.5, 0.25, 0.5]
    output[0, 4 + gate.CLASS_NAMES.index("Person"), 0] = 0.9
    saved = gate.INPUT_WIDTH, gate.INPUT_HEIGHT
    gate.INPUT_WIDTH, gate.INPUT_HEIGHT = 288, 416  # a stale value must not matter
    try:
        # 640x480 letterboxed into 416: scale 0.65, pad_top 52.
        (_, _, box), = gate.decode(output, 0.65, 0, 52, 640, 480)
    finally:
        gate.INPUT_WIDTH, gate.INPUT_HEIGHT = saved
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


def test_recommend_breaks_ties_by_the_config_rule_and_respects_precision():
    curve = [
        {"threshold": 0.2, "f2": 0.8, "precision": 0.4},
        {"threshold": 0.3, "f2": 0.8, "precision": 0.6},
        {"threshold": 0.4, "f2": 0.7, "precision": 0.9},
        {"threshold": 0.5, "f2": None, "precision": None},
    ]
    assert gate.TIE == "lower"
    assert gate.recommend(curve)["threshold"] == 0.2
    assert gate.recommend(curve, tie="higher")["threshold"] == 0.3
    assert gate.recommend(curve, min_precision=0.5)["threshold"] == 0.3
    assert gate.recommend(curve, min_precision=0.8)["threshold"] == 0.4
    assert gate.recommend(curve, min_precision=0.95) is None


def test_app_thresholds_come_from_the_shared_config():
    import safety_config

    config = safety_config.load_config()
    rules = gate.app_thresholds()
    assert rules["Person"] == config["classes"]["person"]
    assert rules["Teraffic Barrel"] == config["classes"]["traffic barrel"]  # the model's spelling
    for context in ("Road", "Building", "Traffic sign", "Pedestrian crosswalk"):
        assert context not in rules
    assert len(rules) == 21 and set(rules) <= set(gate.CLASS_NAMES)
    assert gate.CONFIDENCE == config["decode"]["confidence"] == 0.1
    assert (gate.NMS_IOU, gate.MAX_DETECTIONS) == (0.45, 40)
    assert gate.SWEEP == tuple(round(0.10 + 0.05 * i, 2) for i in range(13))
    operating = gate.operating_thresholds()
    assert operating[gate.CLASS_NAMES.index("Road")] == config["context_min_confidence"]
    assert gate.parse_config_thresholds(json.dumps(config)) == rules


def test_old_dart_rules_still_parse_for_git_history():
    text = """
    const _Rule(this.name, this.priority, [this.confidence = 0.55]);
    'person': _Rule('человек', 1, 0.25),
    'guard rail': _Rule('ограждение', 2, 0.35),
    'traffic barrel': _Rule('дорожное ограждение', 2),
    """
    assert gate.parse_app_thresholds(text) == {"Person": 0.25, "Guard rail": 0.35, "Teraffic Barrel": 0.55}


def test_tune_report_flags_low_support_and_lower_decode():
    report = gate.tune_report(
        per_class={"Person": [(0.9, True)] * 20 + [(0.15, True)] * 10 + [(0.12, False)],
                   "Car": [(0.8, True), (0.6, False)]},
        gt_count={"Person": 30, "Car": 1},
        rules={"Person": 0.6, "Car": 0.55, "Bus": 0.55},
        tie="higher",
    )
    person, car, bus = report["Person"], report["Car"], report["Bus"]
    assert person["current"]["recall"] == 0.6667 and not person["low_support"]
    assert person["recommended"]["threshold"] == 0.15
    assert not person["needs_lower_decode_threshold"]  # 0.15 is above the 0.10 decode floor
    # 0.65 and 0.70 both drop the false alarm; the tie goes to the higher one.
    assert car["low_support"] and car["recommended"]["threshold"] == 0.7
    assert bus["gt"] == 0 and bus["recommended"] is None
    assert [row["threshold"] for row in person["curve"]] == list(gate.SWEEP)
    lower = gate.tune_report(per_class={"Car": [(0.8, True), (0.6, False)]}, gt_count={"Car": 1},
                             rules={"Car": 0.55}, tie="lower")
    assert lower["Car"]["recommended"]["threshold"] == 0.65


def test_decode_floor_keeps_low_scores_only_when_asked():
    import numpy as np

    channels = 4 + len(gate.CLASS_NAMES)
    output = np.zeros((1, channels, 2100), dtype=np.float32)
    output[0, :4, 0] = [0.5, 0.5, 0.25, 0.5]
    output[0, 4 + gate.CLASS_NAMES.index("Person"), 0] = 0.05
    assert gate.decode(output, 1, 0, 0, 320, 320) == []
    assert len(gate.decode(output, 1, 0, 0, 320, 320, confidence_floor=0.01)) == 1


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
    assert entry["gt"] == 3 and entry["current"]["tp"] == 2  # both hits are above Person's 0.15
    assert tuned["images"] == 2 and tuned["subset"] == "all"


# ---------------------------------------------------------------- mAP and lists

def test_fast_nms_equals_the_simple_loop():
    import random

    random.seed(3)
    candidates = []
    for _ in range(400):
        x, y = random.uniform(0, 280), random.uniform(0, 280)
        w, h = random.uniform(5, 40), random.uniform(5, 40)
        candidates.append((random.random(), random.randrange(3), [x, y, x + w, y + h]))
    candidates.sort(key=lambda c: -c[0])
    simple = []
    for candidate in candidates:
        if all(p[1] != candidate[1] or gate.iou(p[2], candidate[2]) <= 0.45 for p in simple):
            simple.append(candidate)
            if len(simple) == 300:
                break
    assert gate._nms_fast(candidates, 0.45, 300) == simple


def test_map_matches_ultralytics():
    import numpy as np
    import pytest

    metrics = pytest.importorskip("ultralytics.utils.metrics")
    rng = np.random.default_rng(7)
    records = []
    for _ in range(30):
        truth = []
        for _ in range(rng.integers(1, 5)):
            x, y = rng.uniform(0, 250, 2)
            truth.append((int(rng.integers(0, 3)), [x, y, x + rng.uniform(10, 60), y + rng.uniform(10, 60)]))
        predictions = []
        for cls, box in truth:
            if rng.random() < 0.8:
                jitter = rng.normal(0, 4, 4)
                predictions.append((float(rng.uniform(0.3, 1)), cls, [b + j for b, j in zip(box, jitter)]))
        for _ in range(rng.integers(0, 3)):
            x, y = rng.uniform(0, 250, 2)
            predictions.append((float(rng.uniform(0, 0.6)), int(rng.integers(0, 3)), [x, y, x + 30, y + 30]))
        predictions.sort(key=lambda p: -p[0])
        records.append((predictions, truth))
    ours = gate.map_from(records)
    tp = np.concatenate([gate.match_map(p, t) for p, t in records])
    conf = np.array([q[0] for p, _ in records for q in p])
    pred_cls = np.array([q[1] for p, _ in records for q in p])
    target = np.array([cls for _, t in records for cls, _ in t])
    result = metrics.ap_per_class(tp, conf, pred_cls, target)
    ap = result[5]  # (classes x 10 IoU thresholds)
    assert abs(ours["map50"] - ap[:, 0].mean()) < 1e-3
    assert abs(ours["map50_95"] - ap.mean()) < 1e-3


def test_image_list_skips_comments_and_folders(tmp_path):
    listing = tmp_path / "list.txt"
    listing.write_text("# cleaned test\na.jpg\n\nimages/b.jpg  # kept\n", encoding="utf-8")
    assert gate.read_image_list(listing) == ["a.jpg", "b.jpg"]


# ---------------------------------------------------------------- tables III/IV

def test_tables_person_curve_per_class_rows_and_all_row():
    person, car = gate.CLASS_NAMES.index("Person"), gate.CLASS_NAMES.index("Car")
    box, other = [0, 0, 10, 10], [50, 50, 60, 60]
    rules = {"Person": 0.15, "Car": 0.10}
    records = [
        # matched at the floor, truth classes, mAP predictions, truth boxes
        ([(0.9, person, True), (0.12, person, False), (0.5, car, True)], [person, car],
         [(0.9, person, box), (0.12, person, other), (0.5, car, other)], [(person, box), (car, other)]),
        ([(0.3, person, False)], [person],
         [(0.3, person, other)], [(person, box)]),
    ]
    report = gate.tables_from(records, rules, thresholds=(0.10, 0.15, 0.50))
    rows = {r["threshold"]: r for r in report["table3"]["rows"]}
    assert (rows[0.10]["tp"], rows[0.10]["fp"], rows[0.10]["fn"]) == (1, 2, 1)
    assert rows[0.15]["operating"] and not rows[0.10]["operating"]
    assert (rows[0.15]["fp"], rows[0.50]["fp"], rows[0.50]["fp_per_image"]) == (1, 0, 0.0)
    assert rows[0.15]["f1"] == 0.5  # 2*1 / (2*1 + 1 + 1)
    by_class = {r["class"]: r for r in report["table4"]}
    assert by_class["Person"]["gt"] == 2 and by_class["Car"]["recall"] == 1.0
    total = by_class["all 2 classes"]
    assert (total["tp"], total["fp"], total["fn"]) == (2, 1, 1)
    assert total["ap50"] == round((by_class["Person"]["ap50"] + by_class["Car"]["ap50"]) / 2, 4)
    assert report["images"] == 2 and report["map_all_classes"]["classes"] == 2
    text = gate.tables_markdown({**report, "split": "valid", "subset": "all", "pipeline": "dart",
                                 "model_sha256": "0" * 64})
    assert "| 0.15 **(app)** |" in text and "| all 2 classes |" in text


def test_tables_refuse_a_second_test_run(tmp_path, monkeypatch):
    dataset = tmp_path / "data"
    (dataset / "test" / "images").mkdir(parents=True)
    out = tmp_path / "final"
    out.with_suffix(".json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gate, "tables", lambda args: (_ for _ in ()).throw(AssertionError("must not run")))
    assert gate.main(["--tables", str(out), "--split", "test", "--dataset", str(dataset),
                      "--pipeline", "python"]) == 2


def rectangular(width, height):
    """Pretend a width x height model is loaded (interpreter_for sets these)."""
    import contextlib

    @contextlib.contextmanager
    def loaded():
        saved = gate.INPUT_WIDTH, gate.INPUT_HEIGHT, gate.INPUT_SIZE
        gate.INPUT_WIDTH, gate.INPUT_HEIGHT, gate.INPUT_SIZE = width, height, max(width, height)
        try:
            yield
        finally:
            gate.INPUT_WIDTH, gate.INPUT_HEIGHT, gate.INPUT_SIZE = saved
    return loaded()


def test_rectangular_input_letterbox_and_decode():
    import numpy as np
    from PIL import Image

    with rectangular(288, 416):
        assert gate.input_label() == "288x416"
        assert gate.anchors_for(288, 416) == 2457
        # The phone's portrait frame: 234x416 of picture, 27 px bands.
        tensor, scale, pad_left, pad_top = gate.letterbox(Image.new("RGB", (720, 1280), (255, 0, 0)))
        assert tensor.shape == (416, 288, 3)
        assert (round(scale, 4), pad_left, pad_top) == (0.325, 27, 0)
        assert tensor[0, 26, 0] == np.float32(114 / 255) and tensor[0, 27, 0] == 1.0
        channels = 4 + len(gate.CLASS_NAMES)
        output = np.zeros((1, channels, 2457), dtype=np.float32)
        output[0, :4, 0] = [0.5, 0.5, 0.25, 0.5]  # x and w by 288, y and h by 416
        output[0, 4 + gate.CLASS_NAMES.index("Person"), 0] = 0.9
        (_, _, box), = gate.decode(output, scale, pad_left, pad_top, 720, 1280)
        assert [round(v) for v in box] == [249, 320, 471, 960]
    with rectangular(416, 416):
        assert gate.input_label() == 416  # square: a plain side, as in old reports


def test_portrait_crop_keeps_labels_mostly_inside():
    from PIL import Image

    truth = [(0, [150.0, 10.0, 250.0, 100.0]),   # inside
             (1, [100.0, 10.0, 180.0, 100.0]),   # 40 of 80 px inside: kept, clipped
             (2, [100.0, 10.0, 170.0, 100.0]),   # 30 of 70 px inside: dropped
             (3, [0.0, 0.0, 100.0, 100.0])]      # outside
    crop, kept = gate.portrait_crop(Image.new("RGB", (640, 640)), truth)
    assert crop.size == (360, 640)  # left edge at 140
    assert kept == [(0, [10.0, 10.0, 110.0, 100.0]), (1, [0.0, 10.0, 40.0, 100.0])]
    narrow, all_kept = gate.portrait_crop(Image.new("RGB", (300, 640)), truth)
    assert narrow.size == (300, 640) and len(all_kept) == 4


def test_gate_refuses_a_baseline_of_other_frames():
    current = degraded("Person", BASELINE["classes"]["Person"]["recall"])
    current["settings"] = {**current["settings"], "frames": "portrait 9:16 crops"}
    failures = gate.compare(current, BASELINE)
    assert len(failures) == 1 and "frames" in failures[0]

