"""20-image parity of the evaluation scripts with the app (block 5).

The same photos go through three pipelines, from the same NV21 bytes where
the app is involved:
  phone   the production LocalYoloService on the phone (tool/device_parity.dart)
  dart    the app's Dart NV21 preprocessor on the PC (build/yolo_bridge.exe),
          PC LiteRT, the app's decoder settings — what
          `model_quality_gate.py --pipeline dart` uses for the tables
  python  model_quality_gate.letterbox() from RGB (the older mirror)

    python tool/parity_images.py prepare            # validation images, never test
    adb push build/parity /sdcard/Android/data/kz.navisense.app/files/geo-experiment/
    flutter run --profile -d <device> -t tool/device_parity.dart
    adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/parity/phone.json build/parity/
    python tool/parity_images.py compare --phone build/parity/phone.json

Criterion: every box above the decode floor (+ margin) has a partner of the
same class with IoU >= 0.98 and |confidence difference| <= 0.01.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_quality_gate as gate  # noqa: E402

ROOT = gate.ROOT
OUT = ROOT / "build" / "parity"


def detections_pc(image, interpreter, preprocess, nhwc: bool) -> list[dict]:
    import numpy as np

    width, height = image.size
    tensor, scale, pad_left, pad_top = preprocess(image)
    input_detail = interpreter.get_input_details()[0]
    output_detail = interpreter.get_output_details()[0]
    interpreter.set_tensor(input_detail["index"], tensor[None].astype(np.float32))
    interpreter.invoke()
    decoded = gate.decode(interpreter.get_tensor(output_detail["index"]), scale, pad_left, pad_top, width, height)
    return [{"class_name": gate.CLASS_NAMES[cls], "confidence": round(score, 6), "bbox": [round(v, 3) for v in box]}
            for score, cls, box in decoded]


def prepare(args) -> int:
    import evaluate_person
    from PIL import Image

    folder = args.dataset / args.split / "images"
    names = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    step = max(1, len(names) // args.count)
    chosen = names[::step][:args.count]
    args.out.mkdir(parents=True, exist_ok=True)
    interpreter = gate.interpreter_for(args.model, args.threads)
    nhwc = list(interpreter.get_input_details()[0]["shape"])[-1] == 3
    dart = gate.DartPreprocessor()

    def python_letterbox(image):
        tensor, scale, pad_left, pad_top = gate.letterbox(image)
        return (tensor if nhwc else tensor.transpose(2, 0, 1)), scale, pad_left, pad_top

    manifest, pc = [], {"dart": {}, "python": {}}
    for index, name in enumerate(chosen):
        with Image.open(folder / name) as loaded:
            rgb = loaded.convert("RGB")
        packed, stride = evaluate_person.nv21(rgb)
        file = f"{index:02d}.nv21"
        (args.out / file).write_bytes(packed)
        manifest.append({"name": name, "file": file, "width": rgb.width, "height": rgb.height, "stride": stride})
        pc["dart"][name] = detections_pc(rgb, interpreter, lambda im: dart(im, nhwc), nhwc)
        pc["python"][name] = detections_pc(rgb, interpreter, python_letterbox, nhwc)
    dart.close()
    model_sha = __import__("hashlib").sha256(args.model.read_bytes()).hexdigest()
    (args.out / "manifest.json").write_text(json.dumps({"split": args.split, "model_sha256": model_sha,
                                                        "decode": gate.CONFIG["decode"], "images": manifest},
                                                       indent=2), encoding="utf-8")
    (args.out / "pc.json").write_text(json.dumps(pc, indent=1), encoding="utf-8")
    print(f"{len(manifest)} images from {args.split} in {args.out}")
    print(report(pc["dart"], pc["python"], "dart vs python", args.margin, args.iou, args.conf)["line"])
    return 0


def compare_sets(a: list[dict], b: list[dict], margin: float) -> dict:
    """Greedy same-class matching by IoU; boxes near the decode floor may be
    missing on one side without counting as a difference."""
    floor = gate.CONFIDENCE + margin
    pairs, used = [], set()
    for x in sorted(a, key=lambda d: -d["confidence"]):
        best, best_iou = None, 0.0
        for j, y in enumerate(b):
            if j in used or y["class_name"] != x["class_name"]:
                continue
            overlap = gate.iou(x["bbox"], y["bbox"])
            if overlap > best_iou:
                best, best_iou = j, overlap
        if best is not None and best_iou > 0.5:
            used.add(best)
            pairs.append((x, b[best], best_iou))
        elif x["confidence"] >= floor:
            pairs.append((x, None, 0.0))
    for j, y in enumerate(b):
        if j not in used and y["confidence"] >= floor:
            pairs.append((None, y, 0.0))
    return {"pairs": pairs}


def report(a_all: dict, b_all: dict, label: str, margin: float, min_iou: float, max_conf: float) -> dict:
    worst_iou, worst_conf, unmatched, boxes, failing = 1.0, 0.0, 0, 0, []
    for name in sorted(set(a_all) & set(b_all)):
        for x, y, overlap in compare_sets(a_all[name], b_all[name], margin)["pairs"]:
            boxes += 1
            if x is None or y is None:
                unmatched += 1
                failing.append({"image": name, "only_in": "first" if y is None else "second",
                                "detection": x or y})
                continue
            delta = abs(x["confidence"] - y["confidence"])
            worst_iou, worst_conf = min(worst_iou, overlap), max(worst_conf, delta)
            if overlap < min_iou or delta > max_conf:
                failing.append({"image": name, "class": x["class_name"], "iou": round(overlap, 4),
                                "conf": [x["confidence"], y["confidence"]]})
    passed = not failing
    line = (f"{label}: {len(set(a_all) & set(b_all))} images, {boxes} boxes, unmatched {unmatched}, "
            f"min IoU {worst_iou:.4f}, max |dconf| {worst_conf:.4f} -> {'MATCH' if passed else 'DIFFERENT'}")
    return {"label": label, "passed": passed, "boxes": boxes, "unmatched": unmatched,
            "min_iou": round(worst_iou, 4), "max_conf_diff": round(worst_conf, 4), "failing": failing[:30],
            "line": line}


def compare(args) -> int:
    pc = json.loads((args.out / "pc.json").read_text(encoding="utf-8"))
    phone_doc = json.loads(args.phone.read_text(encoding="utf-8"))
    phone = {item["name"]: item["detections"] for item in phone_doc["images"]}
    results = [report(phone, pc["dart"], "phone vs dart (scripts' pipeline)", args.margin, args.iou, args.conf),
               report(phone, pc["python"], "phone vs python letterbox", args.margin, args.iou, args.conf)]
    for result in results:
        print(result["line"])
    summary = {"phone": {k: phone_doc.get(k) for k in ("device", "xnnpack", "threads", "model_sha256")},
               "criterion": {"min_iou": args.iou, "max_conf_diff": args.conf, "floor_margin": args.margin},
               "results": results}
    (args.out / "parity_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")
    print(f"Written: {args.out / 'parity_report.json'}")
    return 0 if results[0]["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("prepare", "compare"))
    parser.add_argument("--dataset", type=Path, default=gate.DEFAULT_DATASET)
    parser.add_argument("--split", default="valid", help="never the test split")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--model", type=Path, default=ROOT / "assets/models/yolo11n_rod.tflite")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--phone", type=Path, default=OUT / "phone.json")
    parser.add_argument("--iou", type=float, default=0.98)
    parser.add_argument("--conf", type=float, default=0.01)
    parser.add_argument("--margin", type=float, default=0.02, help="boxes below floor+margin may be unmatched")
    args = parser.parse_args(argv)
    if args.split == "test":
        parser.error("use a validation split; the test split is for the single final run")
    return prepare(args) if args.command == "prepare" else compare(args)


if __name__ == "__main__":
    sys.exit(main())
