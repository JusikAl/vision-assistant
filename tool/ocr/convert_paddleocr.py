"""Rebuild android/app/src/main/assets/ocr/ from the official PaddleOCR models.

Use a separate Python 3.12 venv:
    pip install paddlepaddle==3.1.1 paddle2onnx==2.1.0 onnx onnxruntime huggingface_hub pyyaml
    python tool/ocr/convert_paddleocr.py <work_dir>
paddle2onnx 2.1.0 does not load with paddlepaddle 3.2+ on Windows.
tool/ocr/ocr_reference.py is the Python mirror of OcrEngine.kt for checks.
"""
import os
import shutil
import sys

import yaml
from huggingface_hub import hf_hub_download
import paddle

os.add_dll_directory(os.path.join(os.path.dirname(paddle.__file__), "libs"))
import paddle2onnx  # noqa: E402

MODELS = {"PP-OCRv5_mobile_det": "det.onnx", "cyrillic_PP-OCRv5_mobile_rec": "rec_cyrillic.onnx"}
ASSETS = os.path.join(os.path.dirname(__file__), "..", "..", "android", "app", "src", "main", "assets", "ocr")

work = sys.argv[1]
for model, target in MODELS.items():
    folder = os.path.join(work, model)
    for name in ("inference.json", "inference.pdiparams", "inference.yml"):
        hf_hub_download(f"PaddlePaddle/{model}", name, local_dir=folder)
    out = os.path.join(work, f"{model}.onnx")
    paddle2onnx.export(os.path.join(folder, "inference.json"), os.path.join(folder, "inference.pdiparams"),
                       out, opset_version=14)
    shutil.copy(out, os.path.join(ASSETS, target))
    if "rec" in model:
        chars = yaml.safe_load(open(os.path.join(folder, "inference.yml"), encoding="utf-8"))
        chars = [str(c) for c in chars["PostProcess"]["character_dict"]]
        with open(os.path.join(ASSETS, "rec_cyrillic_dict.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(chars) + "\n")
print("done")
