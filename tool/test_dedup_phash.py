"""Unit tests for dedup_phash.py on tiny synthetic images (no dataset)."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dedup_phash as dedup  # noqa: E402

pytest.importorskip("imagehash")


def test_hamming_counts_bits():
    assert list(dedup.hamming([0, 0b1011, 2**64 - 1], 0)) == [0, 3, 64]


def picture(path: Path, seed: int, size=(96, 64)):
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(seed)
    blocks = rng.integers(0, 255, (8, 12, 3), dtype=np.uint8)
    Image.fromarray(blocks).resize(size, Image.NEAREST).save(path, quality=95)


def test_copies_and_near_copies_are_removed_others_kept(tmp_path):
    for split in ("train", "valid", "test"):
        (tmp_path / split / "images").mkdir(parents=True)
    picture(tmp_path / "train/images/a.jpg", 1)
    picture(tmp_path / "valid/images/b.jpg", 2)
    shutil.copy(tmp_path / "train/images/a.jpg", tmp_path / "test/images/copy.jpg")  # byte copy
    picture(tmp_path / "test/images/resized.jpg", 2, size=(192, 128))  # same picture, other size
    picture(tmp_path / "test/images/new.jpg", 3)
    out = tmp_path / "clean"
    assert dedup.main(["--dataset", str(tmp_path), "--out", str(out), "--cache", str(tmp_path / "cache.json"),
                       "--workers", "1"]) == 0
    summary = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    removed = {r["name"]: r for r in summary["removed"]}
    assert set(removed) == {"test/copy.jpg", "test/resized.jpg"}
    assert removed["test/copy.jpg"]["sha256_exact"] and removed["test/copy.jpg"]["nearest"] == "train/a.jpg"
    assert removed["test/resized.jpg"]["nearest"] == "valid/b.jpg"
    assert summary["counts"]["kept"] == 1 and summary["counts"]["sha256_exact"] == 1
    kept = [line for line in out.with_suffix(".txt").read_text(encoding="utf-8").splitlines()
            if not line.startswith("#")]
    assert kept == ["new.jpg"]
    # A second run uses the cache and gives the same answer.
    assert dedup.main(["--dataset", str(tmp_path), "--out", str(out), "--cache", str(tmp_path / "cache.json"),
                       "--workers", "1"]) == 0
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8")) == summary
