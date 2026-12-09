"""Cleans the ROD test split of near-duplicates of training/validation images.

Every test image gets a 64-bit perceptual hash (imagehash.phash, 8x8) and is
compared with every train and valid image. A test image is removed when the
Hamming distance to any of them is at most --bits (8 by default). Byte-exact
copies (SHA-256) are counted too; they always have distance 0, so they are a
subset of the removed images.

    python tool/dedup_phash.py
    # -> tool/quality/test_clean.txt   names of the kept test images
    #    tool/quality/test_clean.json  threshold, counts, every removed image
    #                                  with its nearest train/valid image

The kept list is what the one final test run uses:
    python tool/model_quality_gate.py --tables tool/quality/test_final --split test --all-images \\
        --image-list tool/quality/test_clean.txt
Needs Pillow, numpy and imagehash. Hashes are cached (build/phash_cache.json).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "tool" / "quality"
DEFAULT_DATASET = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset"
                   "/versions/4/ROD-Dataset/dataset")
SUFFIXES = {".jpg", ".jpeg", ".png"}
REFERENCE_SPLITS = ("train", "valid")


def image_hashes(path: str) -> tuple[int, str]:
    """(64-bit pHash as an int, SHA-256 of the file bytes)."""
    import imagehash
    from PIL import Image

    data = Path(path).read_bytes()
    with Image.open(path) as image:
        value = imagehash.phash(image, hash_size=8)
    return int(str(value), 16), hashlib.sha256(data).hexdigest()


def hamming(a, b):
    """Bit distance between uint64 arrays (broadcasting)."""
    import numpy as np

    x = np.bitwise_xor(np.asarray(a, dtype=np.uint64), np.asarray(b, dtype=np.uint64))
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(x).astype(np.int64)
    bytes_ = x.view(np.uint8).reshape(*x.shape, 8)
    return np.unpackbits(bytes_, axis=-1).sum(axis=-1).astype(np.int64)


def list_split(dataset: Path, split: str) -> list[Path]:
    folder = dataset / split / "images"
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in SUFFIXES)


def hash_all(paths: list[Path], cache_file: Path, workers: int) -> dict[str, tuple[int, str]]:
    cache = {}
    if cache_file.is_file():
        cache = json.loads(cache_file.read_text(encoding="utf-8"))

    def key(path: Path) -> str:
        stat = path.stat()
        return f"{path}|{stat.st_size}|{int(stat.st_mtime)}"

    todo = [p for p in paths if key(p) not in cache]
    if todo:
        print(f"hashing {len(todo)} images ({len(paths) - len(todo)} cached)", file=sys.stderr)
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for index, (path, result) in enumerate(zip(todo, pool.map(image_hashes, map(str, todo), chunksize=64))):
                cache[key(path)] = [str(result[0]), result[1]]
                if (index + 1) % 2000 == 0:
                    print(f"  {index + 1}/{len(todo)}", file=sys.stderr)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache), encoding="utf-8")
    return {str(p): (int(cache[key(p)][0]), cache[key(p)][1]) for p in paths}


def clean(test: dict[str, tuple[int, str]], reference: dict[str, tuple[int, str]], bits: int) -> dict:
    """Decides every test image. Keys are 'split/name' labels."""
    import numpy as np

    ref_names = list(reference)
    ref_hashes = np.array([reference[n][0] for n in ref_names], dtype=np.uint64)
    ref_sha = {}
    for name in ref_names:
        ref_sha.setdefault(reference[name][1], name)
    removed, kept, histogram = [], [], [0] * 65
    for name, (value, sha) in test.items():
        distances = hamming(ref_hashes, np.uint64(value)) if len(ref_names) else np.array([64])
        best = int(np.argmin(distances))
        distance = int(distances[best])
        histogram[min(distance, 64)] += 1
        exact = ref_sha.get(sha)
        if distance <= bits or exact:
            removed.append({"name": name, "distance": 0 if exact else distance,
                            "nearest": exact or ref_names[best], "sha256_exact": bool(exact)})
        else:
            kept.append(name)
    return {"removed": removed, "kept": kept, "histogram": histogram}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--bits", type=int, default=8, help="remove at Hamming distance <= bits (of 64)")
    parser.add_argument("--out", type=Path, default=QUALITY / "test_clean")
    parser.add_argument("--cache", type=Path, default=ROOT / "build" / "phash_cache.json")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = parser.parse_args(argv)

    if not (args.dataset / "test" / "images").is_dir():
        print(f"Dataset not found: {args.dataset}", file=sys.stderr)
        return 2
    splits = {split: list_split(args.dataset, split) for split in ("test", *REFERENCE_SPLITS)}
    hashes = hash_all([p for paths in splits.values() for p in paths], args.cache, args.workers)

    def labelled(split):
        return {f"{split}/{p.name}": hashes[str(p)] for p in splits[split]}

    reference = {k: v for split in REFERENCE_SPLITS for k, v in labelled(split).items()}
    result = clean(labelled("test"), reference, args.bits)
    removed = result["removed"]
    summary = {
        "hash": "imagehash.phash, 64 bit (8x8 DCT)",
        "threshold_bits": args.bits,
        "rule": "test image removed if Hamming distance <= threshold to any train or valid image",
        "counts": {
            "test": len(splits["test"]),
            "reference": {split: len(splits[split]) for split in REFERENCE_SPLITS},
            "removed": len(removed),
            "kept": len(result["kept"]),
            "sha256_exact": sum(r["sha256_exact"] for r in removed),
            "removed_nearest_in": {split: sum(r["nearest"].startswith(split + "/") for r in removed)
                                   for split in REFERENCE_SPLITS},
        },
        "distance_histogram": {str(d): n for d, n in enumerate(result["histogram"][:17]) if n},
        "removed": sorted(removed, key=lambda r: (r["distance"], r["name"])),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                             encoding="utf-8")
    lines = [f"# ROD test images kept after pHash cleaning (<= {args.bits} bits to train/valid removed).",
             f"# {len(result['kept'])} of {len(splits['test'])}; see {args.out.with_suffix('.json').name}."]
    lines += [name.split("/", 1)[1] for name in sorted(result["kept"])]
    args.out.with_suffix(".txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    counts = summary["counts"]
    print(f"Removed {counts['removed']} of {counts['test']} test images at <= {args.bits} bits "
          f"(SHA-256 exact copies: {counts['sha256_exact']}); kept {counts['kept']}.")
    print(f"Written: {args.out.with_suffix('.txt')}, {args.out.with_suffix('.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
