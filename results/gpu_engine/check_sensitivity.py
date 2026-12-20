"""Do the limits of the app's GPU check separate 16-bit rounding from a wrong driver?

Runs the app's check pictures through the checkpoint on the PC (32-bit, 16-bit,
and 16-bit with one fault injected into one layer) and prints the two errors
that lib/services/yolo_self_check.dart limits: the largest confidence
difference (limit 0.02) and the largest box difference of visible boxes (0.01).

    .venv\\Scripts\\python.exe results/gpu_engine/check_sensitivity.py --out results/gpu_engine/check_sensitivity.json
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "results" / "gpu_engine"), str(ROOT / "results" / "rect_input")]

import gpu_check_asset as asset  # noqa: E402
from engine_parity import FLOAT16, HalfModel  # noqa: E402

LIMITS = (0.02, 0.01)


def errors(outputs, answers):
    """The worst picture decides."""
    return tuple(max(column) for column in zip(*(one(o, e) for o, e in zip(outputs, answers))))


def one(output, expected):
    visible = expected[4:].max(axis=0) >= 0.05
    if not np.isfinite(output).all():
        return float("inf"), float("inf")
    return (float(np.abs(output[4:] - expected[4:]).max()), float(np.abs(output[:4] - expected[:4])[:, visible].max()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    seeds = asset.seeds()
    expected = np.fromfile(asset.ASSET, dtype="<i2").reshape(len(seeds), 29, -1) / asset.SCALE
    tensor = np.concatenate([asset.picture(seed) for seed in seeds])
    model = HalfModel(FLOAT16, 4)
    report = {"limits": LIMITS, "float16": errors(model.output_for(tensor), expected)}

    def row(value):  # one output row of 64 columns and 16 channels, as in LiteRT issue 10192
        value[:, :16, value.shape[2] // 2, :64] = 0

    def channel(value):  # one channel lost
        value[:, 0] = 0

    def noise(value):  # 5 % error everywhere
        value.mul_(1 + 0.05 * torch.randn_like(value))

    convs = [m for m in model.net.modules() if isinstance(m, torch.nn.Conv2d) and m.weight.requires_grad is not None]
    torch.manual_seed(0)
    for name, fault in (("row_lost", row), ("channel_lost", channel), ("noise_5_percent", noise)):
        caught, missed = 0, []
        for index, conv in enumerate(convs):
            def hook(_, __, value, fault=fault):
                value = value.clone()
                fault(value)
                return value

            handle = conv.register_forward_hook(hook)
            found = errors(model.output_for(tensor), expected)
            handle.remove()
            if found[0] > LIMITS[0] or found[1] > LIMITS[1]:
                caught += 1
            else:
                missed.append((index, round(found[0], 4), round(found[1], 4)))
        report[name] = {"layers": len(convs), "caught": caught, "worst_missed_confidence_error":
                        max((m[1] for m in missed), default=None), "median_missed_confidence_error":
                        float(np.median([m[1] for m in missed])) if missed else None}
    print(json.dumps(report, indent=1))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
