"""Scores the phone's own answers (gpu_probe.c) against the computer's.

    .venv\\Scripts\\python.exe results/gpu_engine/probe_score.py --reference   # float32 and INT8 on this PC
    .venv\\Scripts\\python.exe results/gpu_engine/probe_score.py fp16 --out results/gpu_engine/phone_fp16.json

Inputs: build/gpu_probe/inputs.f16 and names.txt (probe_inputs.py), outputs
build/gpu_probe/out_<name>.f32. Decoder, thresholds, labels and matching are
those of engine_parity.py.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "results" / "rect_input")]
import rect_parity as base  # noqa: E402
from rect_parity import evaluate_person, gate  # noqa: E402

FOLDER = ROOT / "build" / "gpu_probe"
SHAPE = (29, 2457)
MODELS = {"pc_float32": "yolo11n_rod_float.tflite", "pc_int8": "yolo11n_rod.tflite"}


def reference():
    from ai_edge_litert.interpreter import Interpreter

    inputs = np.memmap(FOLDER / "inputs.f16", "<f2", "r").reshape(-1, 1, 3, 416, 288)
    for name, file in MODELS.items():
        engine = Interpreter(model_path=str(ROOT / "assets" / "models" / file), num_threads=4)
        engine.allocate_tensors()
        first, last = engine.get_input_details()[0], engine.get_output_details()[0]
        with open(FOLDER / f"out_{name}.f32", "wb") as out:
            for x in inputs:
                x = np.asarray(x, np.float32)
                engine.set_tensor(first["index"], x if first["shape"][1] == 3 else x.transpose(0, 2, 3, 1))
                engine.invoke()
                engine.get_tensor(last["index"]).astype("<f4").tofile(out)
        print(name, "done", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.reference:
        reference()
        raise SystemExit

    photos = (FOLDER / "names.txt").read_text(encoding="utf-8").split("\n")
    models = ["pc_int8", "pc_float32", *args.names]
    outputs = {m: np.memmap(FOLDER / f"out_{m}.f32", "<f4", "r").reshape(-1, *SHAPE) for m in models}
    count = min(len(o) for o in outputs.values())
    rules = gate.app_thresholds()
    lower = {k.lower(): v for k, v in rules.items()}
    data = gate.DEFAULT_DATASET / "valid"
    images, shown = [], {m: [] for m in models}
    bridge = evaluate_person.DartBridge(gate.DART_BRIDGE)
    try:
        for i, photo in enumerate(photos[:count]):
            with Image.open(data / "images" / photo) as image:
                truth = gate.ground_truth(data / "labels" / (Path(photo).stem + ".txt"), *image.size)
                crop, kept = base.portrait_crop(image.convert("RGB"), truth)
            packed, stride = evaluate_person.nv21(crop)
            (FOLDER / "frame.nv21").write_bytes(packed)
            # The decoder maps boxes back with the geometry of the last prepare.
            bridge.call(op="prepare", input=str(FOLDER / "frame.nv21"), output=str(FOLDER / "input.f32"), width=crop.width,
                        height=crop.height, stride=int(stride), nhwc=False, input_width=288, input_height=416)
            kept = [(c, b) for c, b in kept if gate.CLASS_NAMES[c] in rules]
            record = {"gt": {}, "scored": {}}
            for c, _ in kept:
                key = gate.CLASS_NAMES[c].lower()
                record["gt"][key] = record["gt"].get(key, 0) + 1
            for m in models:
                np.asarray(outputs[m][i]).tofile(FOLDER / "output.f32")
                found = bridge.call(op="decode", input=str(FOLDER / "output.f32"), shape=[1, *SHAPE])["detections"]
                record["scored"][m] = [(gate.CLASS_NAMES[c].lower(), s, hit) for s, c, hit in
                                       gate.match(base.warnings(found, {n: 0.0 for n in rules}), kept)]
                shown[m].append(base.warnings(found, rules))
            images.append(record)
    finally:
        bridge.close()

    report = {"pictures": count, "engines": {}, "against_pc_float32": {}, "against_pc_int8": {}}
    rows = {m: base.totals(images, m, lower) for m in models}
    for m in models:
        report["engines"][m] = base.summary(rows[m])
        if m == "pc_int8":
            continue
        report["against_pc_int8"][m] = base.bootstrap_difference(rows["pc_int8"], rows[m])
        if m == "pc_float32":
            continue
        pairs = [base.pair_up(a, b) for a, b in zip(shown["pc_float32"], shown[m])]
        moves = np.abs([p[1] for matches, _, _ in pairs for p in matches])
        raw = np.abs(outputs[m][:count] - outputs["pc_float32"][:count])
        report["against_pc_float32"][m] = {
            "warnings_matched": len(moves), "only_pc": sum(p[1] for p in pairs), "only_phone": sum(p[2] for p in pairs),
            "confidence_difference_median": round(float(np.median(moves)), 4),
            "confidence_difference_p99": round(float(np.percentile(moves, 99)), 4),
            "largest_confidence_error_per_picture": {
                str(q): round(float(np.percentile(raw[:, 4:].max((1, 2)), q)), 4) for q in (50, 95, 100)}}
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
