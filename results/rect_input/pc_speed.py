"""Median invoke time of the model variants on this PC (LiteRT, XNNPACK).

Only the ratio between variants means anything: the phone is slower and its
ratio between FP32 and INT8 may differ. Run with nothing else busy.

    .venv\\Scripts\\python.exe results/rect_input/pc_speed.py --out results/rect_input/pc_speed.json
"""
import argparse
import json
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VARIANTS = ROOT / "build" / "model_variants"
MODELS = ["rod_e416.tflite", "rod_r416x256.tflite", "rod_e416q.tflite", "rod_r416x256q.tflite",
          "rod_r416x256qp.tflite", "rod_r416x288.tflite", "rod_r416x288q.tflite"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--rounds", type=int, default=3, help="models are visited in turn this many times")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    import numpy as np
    from ai_edge_litert.interpreter import Interpreter

    loaded = {}
    for name in MODELS:
        path = VARIANTS / name
        if not path.exists():
            continue
        interpreter = Interpreter(model_path=str(path), num_threads=args.threads)
        interpreter.allocate_tensors()
        detail = interpreter.get_input_details()[0]
        tensor = np.random.default_rng(0).random(detail["shape"], dtype=np.float32)
        loaded[name] = (interpreter, detail, tensor, [])
    for _ in range(args.rounds):  # interleaved, so drift hits every model alike
        for name, (interpreter, detail, tensor, times) in loaded.items():
            for _ in range(5):
                interpreter.set_tensor(detail["index"], tensor)
                interpreter.invoke()
            for _ in range(args.runs):
                interpreter.set_tensor(detail["index"], tensor)
                start = time.perf_counter()
                interpreter.invoke()
                times.append((time.perf_counter() - start) * 1000)
    report = {"threads": args.threads, "runs_per_model": args.runs * args.rounds, "models": {}}
    for name, (_, detail, _, times) in loaded.items():
        report["models"][name] = {"input_shape": [int(v) for v in detail["shape"]],
                                  "invoke_ms_p50": round(statistics.median(times), 2),
                                  "invoke_ms_p90": round(sorted(times)[int(0.9 * (len(times) - 1))], 2)}
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
