"""Can ordinary rounding explain the 16-bit error of the phone's GPU?

On the phone (Adreno 610, builds 21 and 22) the 16-bit engine misses the app's
check: confidence error 0.0270 on the first picture, box error 0.0017.
engine_parity.py emulates 16 bits with PyTorch, which computes inside a
convolution in 32 bits. This one also adds up in 16 bits, four channels at a
time, and computes 3x3 convolutions with a Winograd transform, as LiteRT's
OpenCL kernels may do.

Result: only in part. The third picture then errs by 0.03-0.04, like the phone,
but the first by 0.004-0.006, a quarter of the phone's error. So the emulation
does not stand in for the phone; probe_score.py scores the phone's own answers.

    .venv\\Scripts\\python.exe results/gpu_engine/phone_float16.py
"""
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool"), str(ROOT / "results" / "gpu_engine"), str(ROOT / "results" / "rect_input")]

from engine_parity import FLOAT16, HalfModel  # noqa: E402

POINTS = [0.0, 0.5 ** 0.5, -(0.5 ** 0.5), 2 ** 0.5, -(2 ** 0.5)]


def powers(rows):
    """LiteRT's GetTransposedMatrixForWinograd(6, rows): five points and infinity."""
    matrix = np.array([[p ** y for p in POINTS] + [1.0 if y == rows - 1 else 0.0] for y in range(rows)])
    return torch.tensor(matrix, dtype=torch.float64)


A = powers(4)  # 4x6, output
G = powers(3).T  # 6x3, weights
B = torch.linalg.inv(powers(6))  # 6x6, input


def add_up(terms):
    """Sum over the first dimension, rounding to 16 bits after every addition."""
    total = terms[0]
    for term in terms[1:]:
        total = total + term
    return total


def winograd(x, weight, bias):
    """3x3 convolution, stride 1, padding 1, every step in float16."""
    n, _, height, width = x.shape
    out, channels = weight.shape[:2]
    down, right = -height % 4, -width % 4
    tiles = F.pad(x, (1, 1 + right, 1, 1 + down)).unfold(2, 6, 4).unfold(3, 6, 4)  # n c ty tx 6 6
    b, a = B.to(x), A.to(x)
    # Weights are transformed ahead of time in 32 bits, then stored in 16.
    g = G.to(x.device).float()
    kernel = (g @ weight.float() @ g.T).half()  # o c 6 6

    def apply(matrix, value, dim):
        value = value.movedim(dim, 0)
        return torch.stack([add_up([row[i] * value[i] for i in range(len(row))]) for row in matrix]).movedim(0, dim)

    tiles = apply(b, apply(b, tiles, 4), 5)
    # Four channels at a time, as the kernels read them.
    total = None
    for start in range(0, channels, 4):
        part = torch.einsum("nchwij,ocij->nohwij", tiles[:, start:start + 4], kernel[:, start:start + 4])
        total = part if total is None else total + part
    result = apply(a, apply(a, total, 4), 5)  # n o ty tx 4 4
    result = result.permute(0, 1, 2, 4, 3, 5).reshape(n, out, result.shape[2] * 4, result.shape[3] * 4)
    result = result[:, :, :height, :width]
    return result if bias is None else result + bias.view(1, -1, 1, 1)


def plain(x, conv):
    """Other convolutions: four input channels at a time, added up in float16."""
    total = None
    for start in range(0, conv.in_channels, 4):
        part = F.conv2d(x[:, start:start + 4], conv.weight[:, start:start + 4], None, conv.stride, conv.padding, conv.dilation)
        total = part if total is None else total + part
    return total if conv.bias is None else total + conv.bias.view(1, -1, 1, 1)


class PhoneLikeModel(HalfModel):
    def __init__(self, path=FLOAT16, threads=4, use_winograd=True):
        super().__init__(path, threads)
        for module in self.net.modules():
            if not isinstance(module, torch.nn.Conv2d) or module.groups != 1:
                continue
            three = module.kernel_size == (3, 3) and module.stride == (1, 1) and module.padding == (1, 1)
            if three and use_winograd:
                module.forward = lambda x, m=module: winograd(x, m.weight, m.bias)
            else:
                module.forward = lambda x, m=module: plain(x, m)


if __name__ == "__main__":
    import gpu_check_asset as asset
    from check_sensitivity import one

    seeds = asset.seeds()
    expected = np.fromfile(asset.ASSET, dtype="<i2").reshape(len(seeds), 29, -1) / asset.SCALE
    # The transform itself is exact in 64 bits.
    x, w = torch.randn(1, 5, 13, 9, dtype=torch.float64), torch.randn(7, 5, 3, 3, dtype=torch.float64)
    g = G
    tiles = F.pad(x, (1, 1 + -9 % 4, 1, 1 + -13 % 4)).unfold(2, 6, 4).unfold(3, 6, 4)
    y = torch.einsum("ab,nkhwbc,dc->nkhwad", B, tiles, B)
    y = torch.einsum("nkhwij,okij->nohwij", y, torch.einsum("ab,okbd,ed->okae", g, w, g))
    y = torch.einsum("ab,nkhwbc,dc->nkhwad", A, y, A)
    y = y.permute(0, 1, 2, 4, 3, 5).reshape(1, 7, y.shape[2] * 4, y.shape[3] * 4)[:, :, :13, :9]
    print("transform check:", float((y - F.conv2d(x, w, padding=1)).abs().max()))
    for name, model in (("PyTorch 16 bits", HalfModel(FLOAT16, 4)), ("16-bit sums", PhoneLikeModel(use_winograd=False)),
                        ("16-bit sums and Winograd", PhoneLikeModel())):
        errors = [one(model.output_for(asset.picture(seed))[0], answer) for seed, answer in zip(seeds, expected)]
        print(f"{name}: " + "; ".join(f"confidence {c:.4f}, box {b:.4f}" for c, b in errors))
    print("phone, first picture: confidence 0.0270, box 0.0017")
