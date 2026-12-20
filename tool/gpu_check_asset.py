"""Writes the known answers the app compares its GPU engine with.

    .venv\\Scripts\\python.exe tool/gpu_check_asset.py --search 4000   # pick seeds
    .venv\\Scripts\\python.exe tool/gpu_check_asset.py                 # write the asset

The pictures come from the app's own yoloCheckInput with yoloCheckSeeds
(lib/services/yolo_self_check.dart). An answer is the float model's output on
this computer's CPU, stored as little-endian int16, 20000 steps per unit, one
picture after another. Run it again whenever the float model or a picture
changes.
"""
import argparse
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "assets" / "models" / "yolo11n_rod_float.tflite"
ASSET = ROOT / "assets" / "models" / "yolo11n_rod_float_check.bin"
DART = ROOT / "lib" / "services" / "yolo_self_check.dart"
WIDTH, HEIGHT, SCALE = 288, 416, 20000


def seeds() -> list[int]:
    text = re.search(r"const yoloCheckSeeds = \[([\d, ]+)\];", DART.read_text(encoding="utf-8"))[1]
    return [int(v) for v in text.split(",")]


def picture(seed: int) -> np.ndarray:
    """yoloCheckInput in Python, for the seed search and results/gpu_engine."""
    state = seed

    def below(limit):
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        return (state >> 8) % limit

    pixels = np.full((HEIGHT, WIDTH, 3), 114, np.uint8)
    for _ in range(48):
        w, h = 6 + below(WIDTH // 2), 6 + below(HEIGHT // 2)
        left, top = below(WIDTH - 5), below(HEIGHT - 5)
        pixels[top:top + h, left:left + w] = [below(256), below(256), below(256)]
    return (pixels.transpose(2, 0, 1) / np.float32(255)).astype(np.float32)[None]


def engine():
    from ai_edge_litert.interpreter import Interpreter

    interpreter = Interpreter(model_path=str(MODEL), num_threads=4)
    interpreter.allocate_tensors()
    first, last = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
    if list(first["shape"]) != [1, 3, HEIGHT, WIDTH]:
        raise SystemExit(f"unexpected input {first['shape']}")

    def run(tensor):
        interpreter.set_tensor(first["index"], tensor)
        interpreter.invoke()
        return interpreter.get_tensor(last["index"]).copy()

    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--search", type=int, help="print the seeds below this with the most certain objects")
    args = parser.parse_args()
    run = engine()
    if args.search:
        ranked = []
        for seed in range(1, args.search):
            scores = run(picture(seed))[0, 4:].max(axis=1)
            ranked.append((float(np.sort(scores)[-3:].sum()), seed, np.round(np.sort(scores)[-3:], 2).tolist()))
        print(*sorted(ranked, reverse=True)[:8], sep="\n")
        return
    answers = []
    for seed in seeds():
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.f32"
            subprocess.run(["dart", "run", str(ROOT / "tool" / "write_check_input.dart"), str(path), str(WIDTH),
                            str(HEIGHT), str(seed)], check=True, cwd=ROOT, shell=sys.platform == "win32")
            tensor = np.fromfile(path, dtype="<f4").reshape(1, 3, HEIGHT, WIDTH)
        output = run(tensor)
        if not np.isfinite(output).all() or output.max() * SCALE > 32767 or output.min() * SCALE < -32768:
            raise SystemExit(f"output outside the stored range: {output.min()} .. {output.max()}")
        answers.append(np.round(output * SCALE).astype("<i2"))
        print(f"seed {seed}; same picture in Python: {np.array_equal(tensor, picture(seed))}; "
              f"most certain classes: {np.round(np.sort(output[0, 4:].max(axis=1))[-3:], 3).tolist()}")
    np.concatenate(answers).tofile(ASSET)
    print(f"model {hashlib.sha256(MODEL.read_bytes()).hexdigest()}")
    print(f"{ASSET.relative_to(ROOT)}: {ASSET.stat().st_size} bytes")


if __name__ == "__main__":
    main()
