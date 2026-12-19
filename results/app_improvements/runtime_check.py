"""Load every model variant with an old LiteRT runtime (1.4.0, as pinned on Android) and run it.

Prints the runtime version, whether each model loads and runs, and the largest
difference from the reference outputs saved by the current runtime (--save).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from ai_edge_litert import interpreter as litert


def run(model, data):
    i = litert.Interpreter(model_path=str(model), num_threads=4)
    i.allocate_tensors()
    d = i.get_input_details()[0]
    i.set_tensor(d["index"], data[: np.prod(d["shape"])].reshape(d["shape"]).astype(np.float32))
    i.invoke()
    return i.get_tensor(i.get_output_details()[0]["index"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("models", nargs="+")
    p.add_argument("--save", help="write reference outputs (.npz)")
    p.add_argument("--compare", help="reference outputs (.npz) to compare with")
    a = p.parse_args()
    import importlib.metadata as md
    print("runtime", md.version("ai-edge-litert"))
    data = np.random.default_rng(0).random(3 * 416 * 416, dtype=np.float32)
    outs = {}
    for m in a.models:
        try:
            outs[Path(m).name] = run(m, data)
            print("OK ", Path(m).name, outs[Path(m).name].shape)
        except Exception as e:  # noqa: BLE001
            print("FAIL", Path(m).name, type(e).__name__, str(e)[:300])
    if a.save:
        np.savez(a.save, **outs)
    if a.compare:
        ref = np.load(a.compare)
        for k, v in outs.items():
            print("max |diff|", k, float(np.max(np.abs(ref[k] - v))))


if __name__ == "__main__":
    sys.exit(main())
