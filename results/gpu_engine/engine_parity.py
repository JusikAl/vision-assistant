"""Does the detector keep its quality when it moves from the CPU to the GPU?

The phone's CPU engine runs the INT8 288x416 model (the shipped asset). The
GPU engine would run the float 288x416 model, in 32-bit or 16-bit arithmetic.
This compares the three on the same portrait frames, with the app's own
preprocessing, decoder and warning thresholds (the method of
results/rect_input/rect_parity.py, whose code it reuses).

The 16-bit engine is emulated with PyTorch: the same checkpoint with weights
and every intermediate value in float16 on the PC's graphics card. A phone GPU
may round differently inside a convolution, so this shows whether the network
tolerates 16 bits, not what a particular driver does; the app checks the real
driver itself.

    .venv\\Scripts\\python.exe results/gpu_engine/engine_parity.py --out results/gpu_engine/parity.json
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "results" / "rect_input"))

import rect_parity as base  # noqa: E402

WEIGHTS = ROOT / "backend" / "models" / "yolo11n_rod.pt"
INT8 = ROOT / "assets" / "models" / "yolo11n_rod.tflite"
FLOAT32 = ROOT / "build" / "model_variants" / "rod_r416x288.tflite"
# Not a file that exists: the marker of the emulated engine.
FLOAT16 = ROOT / "build" / "model_variants" / "rod_r416x288.torch-float16"

CpuModel = base.Model


class HalfModel:
    """The checkpoint in float16 on the PC GPU, behind rect_parity's Model
    interface. Its output is scaled like the exported model's (0..1 boxes)."""

    def __init__(self, path: Path, threads: int):
        import hashlib

        import torch
        from ultralytics import YOLO

        self.path, self.torch = path, torch
        self.sha256 = hashlib.sha256(WEIGHTS.read_bytes()).hexdigest()
        self.net = YOLO(str(WEIGHTS)).model.fuse().eval().half().cuda()
        self.nhwc, self.height, self.width = False, 416, 288
        self.output_shape = [1, 29, 2457]
        self.invoke_ms = []
        self.scale = torch.tensor([self.width, self.height] * 2, device="cuda").half().view(1, 4, 1)

    def output_for(self, tensor):
        torch = self.torch
        with torch.inference_mode():
            result = self.net(torch.from_numpy(tensor).cuda().half())
            result = result[0] if isinstance(result, (tuple, list)) else result
            # The export divides the boxes by the input size inside the graph.
            result = torch.cat((result[:, :4] / self.scale, result[:, 4:]), 1)
            return result.float().cpu().numpy()

    def detections(self, bridge, raw, tensor_file, out_file, frame):
        import numpy as np

        width, height, stride = frame
        bridge.call(op="prepare", input=str(raw), output=str(tensor_file), width=width, height=height,
                    stride=stride, nhwc=False, input_width=self.width, input_height=self.height)
        tensor = np.fromfile(tensor_file, dtype=np.float32).reshape(1, 3, self.height, self.width)
        start = time.perf_counter()
        output = self.output_for(tensor)
        self.invoke_ms.append((time.perf_counter() - start) * 1000)
        output.astype(np.float32).tofile(out_file)
        return bridge.call(op="decode", input=str(out_file), shape=self.output_shape)["detections"]


def model_for(path: Path, threads: int):
    return HalfModel(path, threads) if path == FLOAT16 else CpuModel(path, threads)


if __name__ == "__main__":
    base.Model = model_for
    base.PAIRS.clear()
    base.PAIRS.update({
        "int8_vs_float32": (INT8, FLOAT32),
        "int8_vs_float16": (INT8, FLOAT16),
        "float32_vs_float16": (FLOAT32, FLOAT16),
    })
    if "--pairs" not in sys.argv:
        sys.argv += ["--pairs", *base.PAIRS]
    base.main()
