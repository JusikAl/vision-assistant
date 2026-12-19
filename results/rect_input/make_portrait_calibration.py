"""Portrait crops of the validation split for INT8 calibration of the
256 x 416 export.

Ultralytics calibrates an export on its `val` images letterboxed into the
model input. For square photos and a 256 x 416 input that is a 256 x 256
picture between grey bands, unlike the phone's frame (234 x 416 with 11 px
side bands). The same centred 9:16 crops as rect_parity.py give the
calibration what the app feeds the model. Only the first `--fraction` of the
sorted validation images is written: the share the square export was
calibrated on (export_tflite.py --fraction 0.15). Never the test split.

    .venv\\Scripts\\python.exe results/rect_input/make_portrait_calibration.py --out build/calib_portrait
then in WSL copy the folder next to the weights and export with a yaml whose
`val` points to it (see results/rect_input/README.md).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tool"))

import model_quality_gate as gate  # noqa: E402
from rect_parity import portrait_crop  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--fraction", type=float, default=0.15)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    from PIL import Image

    images = args.dataset / "valid" / "images"
    labels = args.dataset / "valid" / "labels"
    names = sorted(p.name for p in images.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    names = names[: round(len(names) * args.fraction)]
    (args.out / "images").mkdir(parents=True, exist_ok=True)
    (args.out / "labels").mkdir(parents=True, exist_ok=True)
    for name in names:
        with Image.open(images / name) as image:
            rgb = image.convert("RGB")
            truth = gate.ground_truth(labels / (Path(name).stem + ".txt"), *rgb.size)
            crop, kept = portrait_crop(rgb, truth)
        stem = Path(name).stem
        crop.save(args.out / "images" / f"{stem}.jpg", quality=95)
        lines = []
        for cls, (x1, y1, x2, y2) in kept:
            lines.append(f"{cls} {(x1 + x2) / 2 / crop.width:.6f} {(y1 + y2) / 2 / crop.height:.6f} "
                         f"{(x2 - x1) / crop.width:.6f} {(y2 - y1) / crop.height:.6f}")
        (args.out / "labels" / f"{stem}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"{len(names)} portrait crops in {args.out}")


if __name__ == "__main__":
    main()
