"""Writes the model inputs for the phone probe: portrait crops of validation
photos, spread evenly over the set, prepared by the app's own code.

    .venv\\Scripts\\python.exe results/gpu_engine/probe_inputs.py --count 600

build/gpu_probe/inputs.f16 holds them as little-endian float16, 1x3x416x288
each (the 16-bit engine rounds its input the same way); names.txt the photos.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "results" / "rect_input")]
import evaluate_person  # noqa: E402
import model_quality_gate as gate  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=600)
    args = parser.parse_args()
    out = ROOT / "build" / "gpu_probe"
    images = gate.DEFAULT_DATASET / "valid" / "images"
    names = sorted(p.name for p in images.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    names = [names[int(i)] for i in np.linspace(0, len(names) - 1, args.count)]
    raw, tensor = out / "frame.nv21", out / "input.f32"
    bridge = evaluate_person.DartBridge(gate.DART_BRIDGE)
    try:
        with open(out / "inputs.f16", "wb") as file:
            for name in names:
                with Image.open(images / name) as image:
                    crop, _ = gate.portrait_crop(image.convert("RGB"), [])
                packed, stride = evaluate_person.nv21(crop)
                raw.write_bytes(packed)
                bridge.call(op="prepare", input=str(raw), output=str(tensor), width=crop.width, height=crop.height,
                            stride=int(stride), nhwc=False, input_width=288, input_height=416)
                np.fromfile(tensor, dtype="<f4").astype("<f2").tofile(file)
    finally:
        bridge.close()
    (out / "names.txt").write_text("\n".join(names), encoding="utf-8")
    print(len(names), "inputs,", (out / "inputs.f16").stat().st_size // 2**20, "MB")
