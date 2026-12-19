"""Confidence values each model can output, seen over validation images.

The INT8 exports compute the class score as sigmoid of an 8-bit quantized
logit, so a confidence takes one of about a dozen values (steps of 0.05-0.11)
instead of any value. A threshold between two levels acts like the next level
up, and two exports of the same weights have different levels. FP32 models
are listed for contrast. The images are only resized to the model input:
the levels are a property of the model, not of the preprocessing.

    .venv\\Scripts\\python.exe results/rect_input/confidence_levels.py --out results/rect_input/confidence_levels.json
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))

import model_quality_gate as gate  # noqa: E402

VARIANTS = ROOT / "build" / "model_variants"
MODELS = ["rod_e416.tflite", "rod_e416q.tflite", "rod_r416x256q.tflite", "rod_r416x256qp.tflite",
          "rod_r416x288q.tflite"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--images", type=int, default=150, help="first N sorted validation images")
    parser.add_argument("--floor", type=float, default=0.05)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    import numpy as np
    from ai_edge_litert.interpreter import Interpreter
    from PIL import Image

    folder = args.dataset / "valid" / "images"
    names = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})[: args.images]
    pictures = [Image.open(p).convert("RGB") for p in names]
    report = {"images": len(pictures), "split": "valid", "floor": args.floor, "models": {}}
    for name in MODELS:
        path = VARIANTS / name
        if not path.exists():
            continue
        interpreter = Interpreter(model_path=str(path), num_threads=4)
        interpreter.allocate_tensors()
        detail, output = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
        shape = [int(v) for v in detail["shape"]]
        nhwc = shape[3] == 3
        height, width = (shape[1], shape[2]) if nhwc else (shape[2], shape[3])
        levels = set()
        for picture in pictures:
            tensor = np.asarray(picture.resize((width, height)), dtype=np.float32) / 255
            tensor = tensor[None] if nhwc else tensor.transpose(2, 0, 1)[None]
            interpreter.set_tensor(detail["index"], tensor)
            interpreter.invoke()
            raw = interpreter.get_tensor(output["index"])[0]
            scores = raw[4:] if raw.shape[0] == 29 else raw[:, 4:].T
            levels.update(np.round(scores[scores >= args.floor], 4).tolist())
        ordered = sorted(levels)
        report["models"][name] = {
            "input": f"{width}x{height}",
            "distinct_values": len(ordered),
            # An FP32 model has thousands; list only a quantized model's grid.
            "levels": ordered if len(ordered) <= 40 else None,
        }
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
