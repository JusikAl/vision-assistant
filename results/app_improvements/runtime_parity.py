"""Do two LiteRT runtimes give the same detections for a model? (validation images only)

  prepare  letterbox N validation images to the model's side, save uint8 canvases (.npz)
  run      run a model on them with the installed runtime, save raw outputs (.npz)
  compare  decode both outputs like the app (floor 0.10, NMS 0.45, 40 boxes) and count
           detections at the app thresholds that appear in one runtime and not the other
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]


def prepare(a):
    sys.path.insert(0, str(ROOT / "tool"))
    import model_quality_gate as gate
    from PIL import Image
    gate.INPUT_SIZE = a.side
    names = sorted(p.name for p in (gate.DEFAULT_DATASET / "valid" / "images").iterdir())[:: max(1, 3511 // a.n)][: a.n]
    canvases, geo = [], []
    for n in names:
        with Image.open(gate.DEFAULT_DATASET / "valid" / "images" / n) as im:
            t, s, pl, pt = gate.letterbox(im)
            canvases.append((t * 255).round().astype(np.uint8))
            geo.append([s, pl, pt, im.size[0], im.size[1]])
    np.savez_compressed(a.out, canvas=np.stack(canvases), geo=np.array(geo), names=np.array(names))


def run(a):
    from ai_edge_litert import interpreter as litert
    import importlib.metadata as md
    data = np.load(a.inputs)
    i = litert.Interpreter(model_path=a.model, num_threads=4)
    i.allocate_tensors()
    d = i.get_input_details()[0]
    outs = []
    for c in data["canvas"]:
        x = (c.astype(np.float32) / 255.0)
        x = x.transpose(2, 0, 1)[None] if d["shape"][1] == 3 else x[None]
        i.set_tensor(d["index"], x)
        i.invoke()
        outs.append(i.get_tensor(i.get_output_details()[0]["index"]).copy())
    np.savez_compressed(a.out, out=np.stack(outs), runtime=md.version("ai-edge-litert"))


def compare(a):
    sys.path.insert(0, str(ROOT / "tool"))
    import model_quality_gate as gate
    gate.INPUT_SIZE = a.side
    rules = json.loads(Path(a.thresholds).read_text(encoding="utf-8"))["classes"]
    rules = {c: v["recommended"]["threshold"] for c, v in rules.items() if v.get("recommended")}
    A, B = np.load(a.a), np.load(a.b)
    geo = np.load(a.inputs)["geo"]
    only_a = only_b = both = 0
    score_diffs = []
    for oa, ob, g in zip(A["out"], B["out"], geo):
        da = [d for d in gate.decode(oa, *g) if gate.CLASS_NAMES[d[1]] in rules and d[0] >= rules[gate.CLASS_NAMES[d[1]]]]
        db = [d for d in gate.decode(ob, *g) if gate.CLASS_NAMES[d[1]] in rules and d[0] >= rules[gate.CLASS_NAMES[d[1]]]]
        used = set()
        for s, c, box in da:
            j = next((k for k, (s2, c2, b2) in enumerate(db) if k not in used and c2 == c and gate.iou(box, b2) >= 0.5), None)
            if j is None:
                only_a += 1
            else:
                used.add(j); both += 1; score_diffs.append(abs(s - db[j][0]))
        only_b += len(db) - len(used)
    print(json.dumps({"runtime_a": str(A["runtime"]), "runtime_b": str(B["runtime"]), "images": len(geo),
                      "detections_both": both, "only_a": only_a, "only_b": only_b,
                      "score_diff_median": float(np.median(score_diffs)) if score_diffs else None,
                      "score_diff_max": float(np.max(score_diffs)) if score_diffs else None}))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["prepare", "run", "compare"])
    p.add_argument("--side", type=int, default=416)
    p.add_argument("--n", type=int, default=150)
    p.add_argument("--out"); p.add_argument("--inputs"); p.add_argument("--model")
    p.add_argument("--a"); p.add_argument("--b"); p.add_argument("--thresholds")
    a = p.parse_args()
    {"prepare": prepare, "run": run, "compare": compare}[a.cmd](a)
