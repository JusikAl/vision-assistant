"""Unit tests for compare_metrics.py on synthetic reports (no model or dataset)."""
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare_metrics as cm  # noqa: E402
import model_quality_gate as gate  # noqa: E402


def report(split="valid", person_low_hits=10, sha="a" * 64, low_score=0.3):
    # Person: 20 confident hits, some weak hits at low_score and one false box at 0.30.
    classes = gate.tune_report(
        per_class={"Person": [(0.9, True)] * 20 + [(low_score, True)] * person_low_hits + [(0.3, False)],
                   "Car": [(0.8, True), (0.6, False)]},
        gt_count={"Person": 20 + person_low_hits, "Car": 1},
        rules={"Person": 0.6, "Car": 0.55},
    )
    return {"model_sha256": sha, "split": split, "images": 5, "subset": "all",
            "app_decode_threshold": 0.25, "min_precision": 0.0, "note": "note", "classes": classes}


def test_thresholds_from_number_file_and_bad_input(tmp_path):
    assert cm.thresholds_from("0.55") == (0.55, "0.55 for all")
    with pytest.raises(ValueError, match="sweep grid"):
        cm.thresholds_from("0.57")
    rules = tmp_path / "safety_service.dart"
    rules.write_text("class _Rule {\n  const _Rule(this.name, this.priority, [this.confidence = 0.55]);\n}\n"
                     "  'person': _Rule('человек', 1, 0.25),\n  'car': _Rule('автомобиль', 2),\n",
                     encoding="utf-8")
    assert cm.thresholds_from(str(rules))[0] == {"Person": 0.25, "Car": 0.55}
    config = tmp_path / "safety_thresholds.json"
    config.write_text(json.dumps({"classes": {"person": 0.15, "traffic barrel": 0.35}}), encoding="utf-8")
    assert cm.thresholds_from(str(config))[0] == {"Person": 0.15, "Teraffic Barrel": 0.35}
    with pytest.raises(ValueError, match="not a number, file or git revision"):
        cm.thresholds_from("no-such-revision-xyz")


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_thresholds_from_git_head():
    try:
        subprocess.run(["git", "rev-parse", "HEAD"], cwd=gate.ROOT, capture_output=True, check=True)
    except subprocess.CalledProcessError:
        pytest.skip("not a git checkout")
    rules, label = cm.thresholds_from("HEAD")
    assert label == "git HEAD" and len(rules) == 21 and "Person" in rules


def test_before_and_now_rows_deltas_and_micro_total():
    rows = cm.compare_report(report(), before={"Person": 0.6, "Car": 0.55}, now={"Person": 0.25, "Car": 0.55})
    person, car, total = rows[0], rows[1], rows[-1]
    assert person["class"] == "Person" and total["class"] == "all classes"
    assert (person["before"]["tp"], person["before"]["fp"]) == (20, 0)
    assert (person["now"]["tp"], person["now"]["fp"]) == (30, 1)
    assert person["best_usable"]["threshold"] == 0.25  # tie with 0.30: the config's rule picks the lower
    assert not person["best_below_floor"]
    assert car["low_support"] and car["before"] == car["now"]
    # Micro total sums counts over classes, each at its own threshold.
    assert (total["now"]["tp"], total["now"]["fp"], total["now"]["fn"]) == (31, 2, 0)
    assert total["now"]["recall"] == 1.0 and total["now"]["threshold"] is None


def test_off_grid_or_missing_threshold_is_not_invented():
    entry = report()["classes"]["Person"]
    assert cm.row_at(entry, 0.57) is None and cm.row_at(entry, None) is None
    rows = cm.compare_report(report(), before={"Person": 0.6}, now=0.25)
    assert rows[1]["before"] is None and rows[-1]["before"] is None


def test_cli_prints_both_splits_flags_gaps_and_writes_csv(tmp_path, capsys):
    valid, test = tmp_path / "valid.json", tmp_path / "test.json"
    valid.write_text(json.dumps(report("valid")), encoding="utf-8")
    test.write_text(json.dumps(report("test", person_low_hits=40, sha="b" * 64, low_score=0.2)), encoding="utf-8")
    out = tmp_path / "metrics.csv"
    code = cm.main(["--reports", str(valid), str(test), "--before", "0.6", "--now", "0.25", "--csv", str(out)])
    text = capsys.readouterr().out
    assert code == 0
    assert "valid: 5 images" in text and "test: 5 images" in text
    assert "split against split" in text and "unstable recall" in text
    assert "different models" in text
    lines = list(csv.DictReader(out.open(encoding="utf-8")))
    assert {(line["split"], line["class"]) for line in lines} >= {("valid", "Person"), ("test", "all classes")}
    person = next(line for line in lines if line["split"] == "valid" and line["class"] == "Person")
    assert (person["before_threshold"], person["now_threshold"], person["now_tp"]) == ("0.6", "0.25", "30")


def test_cli_curve_marks_before_now_and_floor(tmp_path, capsys):
    path = tmp_path / "valid.json"
    path.write_text(json.dumps(report()), encoding="utf-8")
    assert cm.main(["--reports", str(path), "--before", "0.6", "--now", "0.25", "--curve", "person"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert next(line for line in lines if line.startswith(" 0.60")).endswith("before")
    assert "now" in next(line for line in lines if line.startswith(" 0.25"))
    assert "below decode floor" in next(line for line in lines if line.startswith(" 0.20"))
    assert cm.main(["--reports", str(path), "--curve", "rocket"]) == 2


def test_cli_without_reports_explains_how_to_make_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cm, "DEFAULT_REPORTS", (tmp_path / "missing.json",))
    assert cm.main([]) == 2
    assert "--tune-thresholds" in capsys.readouterr().err
