"""Local depth evaluation dataset: one manifest row per (image, object).

Layout (backend/depth_dataset/, images and sensor maps are not in git):

  manifest.csv           one row per object with a known distance
  data/<source>/...      images, ground-truth depth (.npy, metres), masks

Manifest columns
  sample_id          unique id
  image_path         relative to backend/
  scene_id           physical place / recording; never split across sets
  scene_type         indoor | outdoor
  object_class       chair, table, door, wall, cabinet, person, car, bike,
                     pole, tree, barrier, curb, stairs, other
  bbox               "x1 y1 x2 y2" in image pixels (empty = not known)
  bbox_source        manual | yolo | gt_mask
  actual_distance_m  measured distance to the object (empty = unknown)
  distance_method    tape | laser | sensor_mask (median sensor depth over
                     the object's mask) | laser_box_p25 (lower quartile of
                     laser depth in the same inner box) | none
  gt_depth_path      optional per-pixel metric ground truth (.npy, metres)
  gt_mask_path       optional object mask (.png, non-zero = object)
  source             where the data comes from (own_phone_tape, nyu_v2, ...)
  camera             capture device (FOV matters for metric models)
  lighting           daylight | overcast | indoor_light | dim | night | unknown
  split              calibration | validation | "" (assigned by `split`)
  notes

Never invent distances: rows without a measurement keep
actual_distance_m empty and are only used for qualitative checks.

Commands (from backend/):
  python scripts/depth_dataset.py import-session experiments/depth_benchmark/da2/* \
      --scene-id home_hallway_1 --scene-type indoor --object-class chair \
      --camera phone_main --lighting indoor_light
  python scripts/depth_dataset.py import-photos photos/*.jpg --distance 2.5 \
      --scene-id street_3 --scene-type outdoor --object-class pole --camera phone_main
  python scripts/depth_dataset.py import-video walk.mp4 --every-ms 500 --distance 3 ...
  python scripts/depth_dataset.py import-nyu
  python scripts/depth_dataset.py import-diode --per-type 120
  python scripts/depth_dataset.py split --validation-share 0.5
  python scripts/depth_dataset.py summary
"""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND / "depth_dataset"
MANIFEST = ROOT / "manifest.csv"
COLUMNS = ["sample_id", "image_path", "scene_id", "scene_type", "object_class", "bbox",
           "bbox_source", "actual_distance_m", "distance_method", "gt_depth_path",
           "gt_mask_path", "source", "camera", "lighting", "split", "notes"]
SCENE_TYPES = {"indoor", "outdoor"}
LIGHTING = {"daylight", "overcast", "indoor_light", "dim", "night", "unknown"}
BUCKETS = [(0.5, 1.0), (1.0, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 5.0)]
CATEGORIES = {
    "indoor": ["chair", "table", "door", "wall", "cabinet", "person", "other"],
    "outdoor": ["person", "car", "bike", "pole", "tree", "barrier", "curb", "stairs", "other"],
}
# YOLO (ROD) class -> dataset category.
YOLO_TO_CATEGORY = {
    "chair": "chair", "bench": "other", "person": "person", "car": "car", "truck": "car",
    "bus": "car", "bike": "bike", "motorcycle": "bike", "electrical pole": "pole",
    "traffic sign": "pole", "tree": "tree", "guard rail": "barrier", "traffic cone": "barrier",
    "teraffic barrel": "barrier", "stairs": "stairs", "dustbin": "other",
}
# NYUv2 40-class labels used as objects (wall/floor/ceiling are not boxes).
NYU_OBJECTS = {2: "cabinet", 4: "chair", 5: "other", 6: "table", 7: "door", 9: "cabinet",
               13: "table", 16: "cabinet", 23: "other", 28: "other", 30: "person",
               31: "other", 32: "other", 33: "other", 35: "other", 36: "other", 38: "other"}
NYU_WALL = 0


def read_manifest(path=None):
    path = path or MANIFEST
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_manifest(rows, path=None):
    path = path or MANIFEST
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in COLUMNS})


def validate_row(row):
    problems = []
    if row.get("scene_type") not in SCENE_TYPES:
        problems.append("scene_type")
    if row.get("lighting") not in LIGHTING:
        problems.append("lighting")
    if not row.get("scene_id"):
        problems.append("scene_id")
    distance = row.get("actual_distance_m")
    if distance:
        try:
            value = float(distance)
            if not (0 < value < 100):
                problems.append("distance range")
        except ValueError:
            problems.append("distance")
        if row.get("distance_method") in ("", "none"):
            problems.append("distance without method")
    if row.get("bbox"):
        try:
            x1, y1, x2, y2 = (float(v) for v in row["bbox"].split())
            if x2 <= x1 or y2 <= y1:
                problems.append("bbox order")
        except ValueError:
            problems.append("bbox")
    for key in ("image_path", "gt_depth_path", "gt_mask_path"):
        if row.get(key) and not (BACKEND / row[key]).exists():
            problems.append(f"missing {key}")
    return problems


def add_rows(new_rows):
    rows = read_manifest()
    known = {r["sample_id"] for r in rows}
    added = 0
    for row in new_rows:
        problems = validate_row(row)
        if problems:
            sys.exit(f"{row.get('sample_id')}: invalid {problems}")
        if row["sample_id"] in known:
            continue
        rows.append(row)
        known.add(row["sample_id"])
        added += 1
    write_manifest(rows)
    print(f"added {added}, manifest has {len(rows)} rows", file=sys.stderr)


def rel(path):
    return Path(path).resolve().relative_to(BACKEND).as_posix()


def yolo_boxes(paths, yolo_class):
    """Highest-confidence box of `yolo_class` per image (None if absent)."""
    from ultralytics import YOLO

    model = YOLO(str(BACKEND / "models" / "yolo11n_rod.pt"))
    boxes = {}
    for path in paths:
        result = model.predict(str(path), conf=0.25, imgsz=640, verbose=False)[0]
        best = None
        for box in result.boxes:
            name = result.names[int(box.cls[0])].lower()
            if name == yolo_class.lower() and (best is None or float(box.conf[0]) > best[0]):
                best = (float(box.conf[0]), box.xyxy[0].tolist())
        boxes[path] = " ".join(f"{v:.1f}" for v in best[1]) if best else ""
    return boxes


def base_row(args, image, distance, method, bbox, bbox_source, sample_id):
    return {
        "sample_id": sample_id, "image_path": rel(image), "scene_id": args.scene_id,
        "scene_type": args.scene_type, "object_class": args.object_class, "bbox": bbox,
        "bbox_source": bbox_source if bbox else "",
        "actual_distance_m": f"{distance:g}" if distance is not None else "",
        "distance_method": method if distance is not None else "none", "source": args.source,
        "camera": args.camera, "lighting": args.lighting, "notes": args.notes or "",
    }


def boxes_for(args, paths):
    if args.bbox:
        return {p: args.bbox for p in paths}, "manual"
    if args.yolo_class:
        return yolo_boxes(paths, args.yolo_class), "yolo"
    return {p: "" for p in paths}, ""


def cmd_import_session(args):
    rows = []
    for session in map(Path, args.sessions):
        meta = json.loads((session / "metadata.json").read_text("utf-8"))
        frames = sorted((session / "frames").glob("*.jpg"))
        boxes, source = boxes_for(args, frames)
        for frame in frames:
            rows.append(base_row(args, frame, float(meta["actual_distance_m"]), args.method,
                                 boxes[frame], source, f"{session.name}/{frame.stem}"))
    add_rows(rows)


def cmd_import_photos(args):
    paths = [Path(p) for p in args.images]
    boxes, source = boxes_for(args, paths)
    rows = [base_row(args, p, args.distance, args.method, boxes[p], source,
                     f"{args.scene_id}/{p.stem}") for p in paths]
    add_rows(rows)


def cmd_import_video(args):
    import cv2

    video = Path(args.video)
    out = ROOT / "data" / args.source / args.scene_id / video.stem
    out.mkdir(parents=True, exist_ok=True)
    capture = cv2.VideoCapture(str(video))
    fps = capture.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, round(fps * args.every_ms / 1000))
    paths, index = [], 0
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        if index % step == 0:
            path = out / f"{index:06d}.jpg"
            cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            paths.append(path)
        index += 1
    boxes, source = boxes_for(args, paths)
    add_rows([base_row(args, p, args.distance, args.method, boxes[p], source,
                       f"{args.scene_id}/{video.stem}/{p.stem}") for p in paths])


def nyu_scene_ids(indices):
    """NYU's official train/test split is by scene and a scene's frames have
    consecutive indices in the labelled set. A run of consecutive test
    indices therefore holds one or more whole scenes: grouping by run may
    merge scenes but never splits one, so calibration and validation
    cannot share a scene."""
    ids, run, previous = [], 0, None
    for index in indices:
        if previous is not None and index != previous + 1:
            run += 1
        ids.append(f"nyu_run_{run:03d}")
        previous = index
    return ids


def cmd_import_nyu(args):
    """NYUv2 official test split (654 frames, Kinect depth in metres) from
    the fast-depth h5 shards, plus 40-class labels matched by pixels."""
    import io
    import tarfile

    import cv2
    import h5py
    import numpy as np
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download
    from PIL import Image

    shards = [hf_hub_download("sayakpaul/nyu_depth_v2", f"data/val-00000{i}.tar", repo_type="dataset")
              for i in (0, 1)]
    labels_table = pq.read_table(hf_hub_download(
        "wyrx/NYUDepthv2_seg", "data/test-00000-of-00001.parquet", repo_type="dataset"))
    label_rows = labels_table.to_pylist()
    label_images = [np.asarray(Image.open(io.BytesIO(r["image"]["bytes"])).convert("RGB"))
                    for r in label_rows]
    label_small = np.stack([np.asarray(Image.fromarray(a).resize((32, 24)), dtype=np.int16)
                            for a in label_images])

    def find_label(rgb):
        small = np.asarray(Image.fromarray(rgb).resize((32, 24)), dtype=np.int16)
        diffs = np.abs(label_small - small).mean(axis=(1, 2, 3))
        best = int(np.argmin(diffs))
        return best if diffs[best] < 2.0 else None

    frames = []
    for shard in shards:
        with tarfile.open(shard) as tar:
            for member in sorted(tar.getmembers(), key=lambda m: m.name):
                if member.name.endswith(".h5"):
                    with h5py.File(io.BytesIO(tar.extractfile(member).read()), "r") as h5:
                        rgb = np.transpose(np.asarray(h5["rgb"]), (1, 2, 0)).astype(np.uint8)
                        frames.append((member.name, rgb, np.asarray(h5["depth"], dtype=np.float32)))
    if args.limit:
        frames = frames[: args.limit]
    scenes = nyu_scene_ids([int(Path(f[0]).stem) for f in frames])
    out = ROOT / "data" / "nyu_v2"
    out.mkdir(parents=True, exist_ok=True)
    rows, unmatched = [], 0
    for (name, rgb, depth), scene in zip(frames, scenes):
        stem = Path(name).stem
        label_index = find_label(rgb)
        if label_index is None:
            unmatched += 1
            continue
        labels = np.asarray(Image.open(io.BytesIO(label_rows[label_index]["label"]["bytes"])))
        image_path = out / f"{stem}.jpg"
        depth_path = out / f"{stem}_depth.npy"
        Image.fromarray(rgb).save(image_path, quality=95)
        np.save(depth_path, depth.astype(np.float16))
        h, w = labels.shape
        for label, category in list(NYU_OBJECTS.items()) + [(NYU_WALL, "wall")]:
            count, components, stats, _ = cv2.connectedComponentsWithStats(
                (labels == label).astype(np.uint8), connectivity=8)
            for c in range(1, count):
                x, y, bw, bh, area = stats[c]
                if area < 0.01 * h * w or bw < 12 or bh < 12:
                    continue
                mask = components == c
                values = depth[mask]
                values = values[np.isfinite(values) & (values > 0)]
                if values.size < 0.8 * area:
                    continue
                distance = float(np.median(values))
                if not 0.3 <= distance <= 10:
                    continue
                mask_path = out / f"{stem}_m{label}_{c}.png"
                Image.fromarray(mask.astype(np.uint8) * 255).save(mask_path)
                rows.append({
                    "sample_id": f"nyu/{stem}/{label}_{c}", "image_path": rel(image_path),
                    "scene_id": scene, "scene_type": "indoor", "object_class": category,
                    "bbox": f"{x} {y} {x + bw} {y + bh}", "bbox_source": "gt_mask",
                    "actual_distance_m": f"{distance:.3f}", "distance_method": "sensor_mask",
                    "gt_depth_path": rel(depth_path), "gt_mask_path": rel(mask_path),
                    "source": "nyu_v2", "camera": "kinect_v1", "lighting": "indoor_light",
                    "notes": "Kinect depth, median over the object mask",
                })
    print(f"NYU frames {len(frames)}, label match failed {unmatched}", file=sys.stderr)
    add_rows(rows)


def diode_samples(path):
    """Stream (filepath, split, scene, depth_b64, mask_b64) out of the 1.9 GB
    FiftyOne samples.json without loading it as one JSON document."""
    import mmap
    import re

    pattern = re.compile(
        rb'"filepath": "([^"]+)".*?"split": "(\w+)".*?"scene": "([^"]+)".*?'
        rb'"depth": \{.*?"base64": "([^"]+)".*?"mask": \{.*?"base64": "([^"]+)"', re.S)
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for m in pattern.finditer(data):
            yield tuple(g.decode() for g in m.groups())


def decode_map(b64):
    import base64
    import io
    import zlib

    import numpy as np

    return np.load(io.BytesIO(zlib.decompress(base64.b64decode(b64))))


def cmd_import_diode(args):
    """DIODE val (laser scanner, metres): outdoor and indoor scans. No object
    masks, so objects are YOLO boxes and the reference is the laser depth of
    the same inner box region (lower quartile) - this measures model and
    calibration error, not the choice of the box statistic."""
    import numpy as np
    from huggingface_hub import hf_hub_download
    from PIL import Image

    sys.path.insert(0, str(BACKEND))
    import depth_roi

    samples = list(diode_samples(hf_hub_download("harpreetsahota/DIODE", "samples.json",
                                                 repo_type="dataset")))
    per_split = {"outdoor": [], "indoor": []}
    seen_scenes = {}
    for sample in samples:
        split = "outdoor" if sample[1].startswith("outdoor") else "indoor"
        scene = sample[2]
        # Spread the budget over scenes instead of many views of one scan.
        if seen_scenes.get(scene, 0) >= args.per_scene:
            continue
        if len(per_split[split]) < args.per_type:
            per_split[split].append(sample)
            seen_scenes[scene] = seen_scenes.get(scene, 0) + 1
    from ultralytics import YOLO

    yolo = YOLO(str(BACKEND / "models" / "yolo11n_rod.pt"))
    out = ROOT / "data" / "diode"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for split, chosen in per_split.items():
        for filepath, _, scene, depth_b64, mask_b64 in chosen:
            local = Path(hf_hub_download("harpreetsahota/DIODE", filepath, repo_type="dataset"))
            stem = Path(filepath).stem
            depth = decode_map(depth_b64).astype(np.float32)
            mask = decode_map(mask_b64)
            depth[(mask <= 0) | ~np.isfinite(depth)] = 0
            image_path = out / f"{stem}.jpg"
            Image.open(local).convert("RGB").save(image_path, quality=95)
            depth_path = out / f"{stem}_depth.npy"
            np.save(depth_path, depth.astype(np.float16))
            result = yolo.predict(str(image_path), conf=0.35, imgsz=640, verbose=False)[0]
            for k, box in enumerate(result.boxes):
                name = result.names[int(box.cls[0])].lower()
                category = YOLO_TO_CATEGORY.get(name)
                if category is None:
                    continue
                bbox = box.xyxy[0].tolist()
                distance = depth_roi.object_distance(depth, bbox)
                if distance is None or not 0.3 <= distance <= 30:
                    continue
                rows.append({
                    "sample_id": f"diode/{stem}/{k}", "image_path": rel(image_path),
                    "scene_id": f"diode_{scene}", "scene_type": split, "object_class": category,
                    "bbox": " ".join(f"{v:.1f}" for v in bbox), "bbox_source": "yolo",
                    "actual_distance_m": f"{distance:.3f}", "distance_method": "laser_box_p25",
                    "gt_depth_path": rel(depth_path), "source": "diode", "camera": "diode_dslr",
                    "lighting": "daylight" if split == "outdoor" else "indoor_light",
                    "notes": f"YOLO {name}; laser lower quartile of the inner box",
                })
    add_rows(rows)


def cmd_split(args):
    """Whole scenes go to one side; the hash makes it reproducible."""
    rows = read_manifest()
    for row in rows:
        if row["source"] in args.external:
            # Another camera: only ever used to check transfer, never to fit.
            row["split"] = "validation"
            continue
        digest = int(hashlib.sha256(row["scene_id"].encode()).hexdigest()[:8], 16)
        row["split"] = "validation" if (digest % 1000) / 1000 < args.validation_share else "calibration"
    write_manifest(rows)
    cmd_summary(args)


def bucket(distance):
    for low, high in BUCKETS:
        if low <= distance < high:
            return f"{low:g}-{high:g}"
    return "<0.5" if distance < 0.5 else ">=5"


def cmd_summary(args):
    rows = read_manifest()
    table, scenes, problems = {}, {}, 0
    for row in rows:
        problems += bool(validate_row(row))
        if not row["actual_distance_m"]:
            continue
        key = (row["source"], row["scene_type"], row["object_class"])
        table.setdefault(key, {}).setdefault(bucket(float(row["actual_distance_m"])), 0)
        table[key][bucket(float(row["actual_distance_m"]))] += 1
        scenes.setdefault((row["source"], row.get("split", "")), set()).add(row["scene_id"])
    labels = [f"{a:g}-{b:g}" for a, b in BUCKETS] + [">=5"]
    print(f"{'source/scene/object':38s}" + "".join(f"{b:>9s}" for b in labels))
    for key in sorted(table):
        print(f"{'/'.join(key):38s}" + "".join(f"{table[key].get(b, 0):9d}" for b in labels))
    for (source, split), ids in sorted(scenes.items()):
        print(f"{source} {split or '-'}: {len(ids)} scenes")
    missing = [f"{t}/{c}" for t, cats in CATEGORIES.items() for c in cats
               if not any(k[1] == t and k[2] == c for k in table)]
    print("categories without measured rows:", ", ".join(missing) or "none")
    print("rows failing validation:", problems)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def capture_args(p, distance_required):
        p.add_argument("--scene-id", required=True)
        p.add_argument("--scene-type", required=True, choices=sorted(SCENE_TYPES))
        p.add_argument("--object-class", required=True)
        p.add_argument("--lighting", default="unknown", choices=sorted(LIGHTING))
        p.add_argument("--camera", default="unknown")
        p.add_argument("--source", default="own_phone_tape")
        p.add_argument("--method", default="tape", choices=["tape", "laser"])
        p.add_argument("--bbox", help='"x1 y1 x2 y2" for all images')
        p.add_argument("--yolo-class", help="take the best YOLO box of this class")
        p.add_argument("--notes")
        if distance_required:
            p.add_argument("--distance", type=float, required=True)

    p = sub.add_parser("import-session")
    p.add_argument("sessions", nargs="+")
    capture_args(p, False)
    p.set_defaults(func=cmd_import_session)
    p = sub.add_parser("import-photos")
    p.add_argument("images", nargs="+")
    capture_args(p, True)
    p.set_defaults(func=cmd_import_photos)
    p = sub.add_parser("import-video")
    p.add_argument("video")
    p.add_argument("--every-ms", type=float, default=500)
    capture_args(p, True)
    p.set_defaults(func=cmd_import_video)
    p = sub.add_parser("import-nyu")
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_import_nyu)
    p = sub.add_parser("import-diode")
    p.add_argument("--per-type", type=int, default=120)
    p.add_argument("--per-scene", type=int, default=3)
    p.set_defaults(func=cmd_import_diode)
    p = sub.add_parser("split")
    p.add_argument("--validation-share", type=float, default=0.5)
    p.add_argument("--external", nargs="*", default=["own_phone_tape"],
                   help="sources kept for validation only")
    p.set_defaults(func=cmd_split)
    p = sub.add_parser("summary")
    p.set_defaults(func=cmd_summary)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
