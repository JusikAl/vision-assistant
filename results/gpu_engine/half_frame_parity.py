"""Does the detector see the same in a frame of half the size?

The phone hands the detector 720x1280 frames; the model sees 234x416 of them.
The ROD validation crops are about 360x640, so every accuracy figure of the
project already describes the half size. Here each crop is enlarged twice to
stand for the phone's frame ("full") and averaged 2x2 back ("half"), without
and with sensor noise (sigma 6 of 255 per pixel of the full frame). What a
real 720x1280 photo has beyond the enlarged crop cannot be tested with ROD.

INT8 model of the app, the app's own preprocessing, decoder and thresholds.

    .venv\\Scripts\\python.exe results/gpu_engine/half_frame_parity.py --step 2 --out results/gpu_engine/half_frame.json
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "results" / "rect_input")]
MODEL = ROOT / "assets" / "models" / "yolo11n_rod.tflite"
VIEWS = ("full", "half", "full_noise", "half_noise")


def shard(job):
    import rect_parity as base
    from PIL import Image
    from rect_parity import evaluate_person, gate

    number, names = job
    folder = ROOT / "build" / "bridge_scratch" / f"half_frame_{number}"
    folder.mkdir(parents=True, exist_ok=True)
    rules, data = gate.app_thresholds(), gate.DEFAULT_DATASET / "valid"
    model, bridge = base.Model(MODEL, 2), evaluate_person.DartBridge(gate.DART_BRIDGE)
    result = []
    try:
        for index, name in names:
            with Image.open(data / "images" / name) as image:
                truth = gate.ground_truth(data / "labels" / (Path(name).stem + ".txt"), *image.size)
                crop, kept = base.portrait_crop(image.convert("RGB"), truth)
            crop = crop.crop((0, 0, crop.width // 2 * 2, crop.height // 2 * 2))
            large = np.asarray(crop.resize((crop.width * 2, crop.height * 2), Image.BICUBIC), np.float32)
            noise = np.random.default_rng(index).normal(0, 6, large.shape).astype(np.float32)
            record = {"gt": {}, "scored": {}, "shown": {}}
            kept = [(c, b) for c, b in kept if gate.CLASS_NAMES[c] in rules]
            for c, _ in kept:
                key = gate.CLASS_NAMES[c].lower()
                record["gt"][key] = record["gt"].get(key, 0) + 1
            for view in VIEWS:
                pixels = np.clip(large + noise, 0, 255) if view.endswith("noise") else large
                scale = 2
                if view.startswith("half"):
                    h, w, _ = pixels.shape
                    pixels, scale = pixels.reshape(h // 2, 2, w // 2, 2, 3).mean((1, 3)), 1
                frame = Image.fromarray((pixels + 0.5).clip(0, 255).astype(np.uint8))
                packed, stride = evaluate_person.nv21(frame)
                (folder / "frame.nv21").write_bytes(packed)
                found = model.detections(bridge, folder / "frame.nv21", folder / "in.f32", folder / "out.f32",
                                         (frame.width, frame.height, int(stride)))
                for d in found:
                    d["bbox"] = [v / scale for v in d["bbox"]]
                record["scored"][view] = [(gate.CLASS_NAMES[c].lower(), s, hit) for s, c, hit in
                                          gate.match(base.warnings(found, {n: 0.0 for n in rules}), kept)]
                record["shown"][view] = base.warnings(found, rules)
            result.append(record)
    finally:
        bridge.close()
    return result


if __name__ == "__main__":
    import rect_parity as base
    from rect_parity import gate

    parser = argparse.ArgumentParser()
    parser.add_argument("--step", type=int, default=2, help="every n-th validation photo")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    names = sorted(p.name for p in (gate.DEFAULT_DATASET / "valid" / "images").iterdir()
                   if p.suffix.lower() in {".jpg", ".jpeg", ".png"})[::args.step]
    names = list(enumerate(names))
    with ProcessPoolExecutor(args.workers) as pool:
        images = [r for part in pool.map(shard, [(i, names[i::args.workers]) for i in range(args.workers)]) for r in part]
    lower = {k.lower(): v for k, v in gate.app_thresholds().items()}
    rows = {view: base.totals(images, view, lower) for view in VIEWS}
    report = {"photos": len(images), "views": {v: base.summary(rows[v]) for v in VIEWS}, "half_minus_full": {}}
    for suffix in ("", "_noise"):
        a, b = "full" + suffix, "half" + suffix
        pairs = [base.pair_up(r["shown"][a], r["shown"][b]) for r in images]
        report["half_minus_full"][suffix.strip("_") or "clean"] = {
            **base.bootstrap_difference(rows[a], rows[b]),
            "same_warnings": sum(len(p[0]) for p in pairs), "only_full": sum(p[1] for p in pairs),
            "only_half": sum(p[2] for p in pairs),
            "classes": {k: base.class_difference(base.class_totals(images, a, lower, k), base.class_totals(images, b, lower, k))
                        for k in ("person", "stairs", "car")}}
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
