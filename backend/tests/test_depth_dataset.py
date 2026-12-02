"""Depth dataset manifest: validation, scene grouping and leak-free split."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import depth_dataset as d  # noqa: E402


def row(**kw):
    base = {"sample_id": "s1", "image_path": "", "scene_id": "room_1", "scene_type": "indoor",
            "object_class": "chair", "bbox": "10 10 50 80", "actual_distance_m": "1.5",
            "distance_method": "tape", "lighting": "indoor_light", "source": "own_phone_tape"}
    base.update(kw)
    return base


def test_valid_row_passes():
    assert d.validate_row(row()) == []


def test_invented_or_broken_values_are_rejected():
    assert "distance without method" in d.validate_row(row(distance_method="none"))
    assert "distance range" in d.validate_row(row(actual_distance_m="-1"))
    assert "distance" in d.validate_row(row(actual_distance_m="far"))
    assert "bbox order" in d.validate_row(row(bbox="50 10 10 80"))
    assert "scene_type" in d.validate_row(row(scene_type="street"))
    assert "lighting" in d.validate_row(row(lighting="sunny"))
    assert "scene_id" in d.validate_row(row(scene_id=""))
    assert "missing image_path" in d.validate_row(row(image_path="nope/missing.jpg"))


def test_unmeasured_row_is_allowed_for_qualitative_use():
    assert d.validate_row(row(actual_distance_m="", distance_method="none")) == []


def test_nyu_runs_never_split_a_scene():
    # Scenes occupy consecutive labelled indices; test frames 10-12 and 20-21.
    assert d.nyu_scene_ids([10, 11, 12, 20, 21, 40]) == [
        "nyu_run_000", "nyu_run_000", "nyu_run_000", "nyu_run_001", "nyu_run_001", "nyu_run_002"]


def test_split_keeps_scenes_whole_reproducible_and_external_apart(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "MANIFEST", tmp_path / "manifest.csv")
    rows = [row(sample_id=f"{s}/{i}", scene_id=s, source="nyu_v2", distance_method="sensor_mask")
            for s in [f"scene_{k}" for k in range(40)] for i in range(5)]
    rows += [row(sample_id=f"phone/{i}", scene_id="hall") for i in range(5)]
    d.write_manifest(rows, tmp_path / "manifest.csv")
    args = SimpleNamespace(validation_share=0.5, external=["own_phone_tape"])
    d.cmd_split(args)
    first = d.read_manifest(tmp_path / "manifest.csv")
    d.cmd_split(args)
    assert d.read_manifest(tmp_path / "manifest.csv") == first  # reproducible
    sides = {}
    for r in first:
        sides.setdefault(r["scene_id"], set()).add(r["split"])
    assert all(len(v) == 1 for v in sides.values())  # no scene on both sides
    assert sides["hall"] == {"validation"}  # external camera never fits
    nyu = [v.pop() for k, v in sides.items() if k != "hall"]
    assert 10 < nyu.count("validation") < 30


def test_distance_buckets():
    assert [d.bucket(v) for v in (0.4, 0.5, 0.99, 1.0, 1.7, 2.5, 4.9, 5.0)] == [
        "<0.5", "0.5-1", "0.5-1", "1-1.5", "1.5-2", "2-3", "3-5", ">=5"]
