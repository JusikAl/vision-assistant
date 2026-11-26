"""Evaluate the unchanged app TFLite with the production Dart NV21/YOLO code.

Host dependencies: ai-edge-litert, numpy, Pillow. No dataset download or training.
Still-image detection accuracy and temporal/voice correctness are separate.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import platform
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

THRESHOLDS = (0.25, 0.35, 0.45, 0.50, 0.60)
ROOT = Path(__file__).resolve().parents[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def iou(a, b):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0.0


def match(ground_truth, predictions, threshold):
    """Score-ordered, one-to-one matching at IoU >= .5; no GT reuse."""
    available = set(range(len(ground_truth)))
    matched, false_positives = {}, []
    ranked = sorted((p for p in predictions if p['confidence'] >= threshold), key=lambda p: -p['confidence'])
    for prediction in ranked:
        best = max(available, key=lambda j: iou(prediction['bbox'], ground_truth[j]), default=None)
        if best is not None and iou(prediction['bbox'], ground_truth[best]) >= .5:
            matched[best] = prediction
            available.remove(best)
        else:
            false_positives.append(prediction)
    return matched, false_positives, sorted(available)


def metric(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    return dict(tp=tp, fp=fp, fn=fn, precision=precision, recall=recall, f1=f1, missed_pedestrians=fn)


def summary(records, threshold):
    tp = fp = fn = central_fp = 0
    for record in records:
        matched, false_positives, missed = match(record['person_gt'], record['person_predictions'], threshold)
        tp += len(matched)
        fp += len(false_positives)
        fn += len(missed)
        central_fp += sum(.35 <= (p['bbox'][0] + p['bbox'][2]) / 2 / record['width'] <= .65 for p in false_positives)
    return dict(threshold=threshold, images=len(records), **metric(tp, fp, fn),
                fp_per_image=fp / len(records) if records else None,
                central_fp_objects=central_fp, false_warning_count=None,
                false_warning_count_status='NOT_MEASURABLE_WITHOUT_ANNOTATED_SEQUENCES')


def select_validation_threshold(rows):
    """Predeclared budget: <=2pp precision loss, <=1 additional FP/100 images."""
    baseline = next(r for r in rows if r['threshold'] == .6)
    eligible = [r for r in rows if r['precision'] is not None and baseline['precision'] is not None
                and r['precision'] >= baseline['precision'] - .02
                and r['fp_per_image'] <= baseline['fp_per_image'] + .01]
    if not eligible:
        return .6
    return max(eligible, key=lambda r: (r['recall'], r['precision'], r['threshold']))['threshold']


def missed_reason(record, gt_index, threshold):
    box = record['person_gt'][gt_index]
    overlaps = [p for p in record['person_predictions'] if iou(p['bbox'], box) >= .5]
    if overlaps:
        best = max(overlaps, key=lambda p: p['confidence'])
        return ('SAFETY_CONFIDENCE_GATE' if best['confidence'] < threshold else 'ONE_TO_ONE_MATCH_CONFLICT', best['confidence'], None)
    removed = [d for d in record['decisions'] if d['class_id'] == 3 and d['reason'] != 'SELECTED' and iou(d['bbox'], box) >= .5]
    if removed:
        best = max(removed, key=lambda d: d['confidence'])
        return ('POSTPROCESS_' + best['reason'], best['confidence'], best['candidate_index'])
    best = record['raw_person_evidence'][gt_index]
    if best['iou'] >= .5 and best['confidence'] >= .05:
        return ('MODEL_CLASS_COMPETITION' if best['winning_class_id'] != 3 else 'MODEL_LOW_CONFIDENCE', best['confidence'], best['candidate_index'])
    return ('MODEL_MISS_OR_LOCALIZATION', best['confidence'], best['candidate_index'])


def labels(data, width, height):
    result = []
    for line in data.decode('utf-8-sig').splitlines():
        if not line.strip():
            continue
        parts = line.split()
        class_id = int(parts[0])
        coordinates = list(map(float, parts[1:]))
        if len(coordinates) == 4:
            cx, cy, w, h = coordinates
        elif len(coordinates) >= 6 and len(coordinates) % 2 == 0:
            xs, ys = coordinates[::2], coordinates[1::2]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            w, h = max(xs) - min(xs), max(ys) - min(ys)
        else:
            raise ValueError('Expected YOLO box or polygon annotation')
        if class_id not in range(25) or not all(math.isfinite(v) for v in (cx, cy, w, h)) or w <= 0 or h <= 0:
            raise ValueError('Invalid ground-truth annotation')
        result.append((class_id, [(cx - w / 2) * width, (cy - h / 2) * height, (cx + w / 2) * width, (cy + h / 2) * height]))
    return result


class DartBridge:
    def __init__(self, executable):
        self.process = subprocess.Popen([str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')

    def call(self, **request):
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError('Dart bridge exited unexpectedly')
        response = json.loads(line)
        if 'error' in response:
            raise RuntimeError(response['error'])
        return response

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=10)
        if self.process.returncode:
            raise RuntimeError('Dart bridge failed')


def nv21(rgb):
    """Full-range BT.601 transport simulation; not a physical camera capture."""
    import numpy as np
    from PIL import Image
    width, height = rgb.size
    stride = (width + 1) // 2 * 2
    yuv = np.asarray(rgb.convert('YCbCr'), dtype=np.uint8)
    y = np.zeros((height, stride), dtype=np.uint8)
    y[:, :width] = yuv[:, :, 0]
    pad = np.pad(yuv[:, :, 1:].astype(np.float32), ((0, height % 2), (0, width % 2), (0, 0)), mode='edge')
    chroma = np.rint(pad.reshape((height + 1) // 2, 2, (width + 1) // 2, 2, 2).mean(axis=(1, 3))).astype(np.uint8)
    vu = np.empty(((height + 1) // 2, stride), dtype=np.uint8)
    vu[:, 0::2] = chroma[:, :, 1]
    vu[:, 1::2] = chroma[:, :, 0]
    return y.tobytes() + vu.tobytes(), stride


def raw_evidence(output, geometry, boxes):
    import numpy as np
    tensor = output.reshape(29, 2100) if output.shape[1] == 29 else output.reshape(2100, 29).T
    multiplier = 320 if np.max(np.abs(tensor[:4, ::7])) <= 2 else 1
    cx, cy, w, h = tensor[:4].astype(np.float64) * multiplier
    x1 = np.clip((cx - w / 2 - geometry['pad_left']) / geometry['scale'], 0, geometry['width'])
    y1 = np.clip((cy - h / 2 - geometry['pad_top']) / geometry['scale'], 0, geometry['height'])
    x2 = np.clip((cx + w / 2 - geometry['pad_left']) / geometry['scale'], 0, geometry['width'])
    y2 = np.clip((cy + h / 2 - geometry['pad_top']) / geometry['scale'], 0, geometry['height'])
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    scores, winning_class = tensor[7], np.argmax(tensor[4:], axis=0)
    result = []
    for box in boxes:
        intersection = np.maximum(0, np.minimum(x2, box[2]) - np.maximum(x1, box[0])) * np.maximum(0, np.minimum(y2, box[3]) - np.maximum(y1, box[1]))
        overlaps = intersection / np.maximum(areas + (box[2] - box[0]) * (box[3] - box[1]) - intersection, 1e-12)
        indexes = np.flatnonzero(overlaps >= .5)
        index = int(indexes[np.argmax(scores[indexes])]) if len(indexes) else int(np.argmax(overlaps))
        result.append(dict(candidate_index=index, iou=float(overlaps[index]), confidence=float(scores[index]), winning_class_id=int(winning_class[index])))
    return result


def timings(records):
    import numpy as np
    result = {}
    for key in ('transport_ms', 'preprocess_ms', 'inference_ms', 'postprocess_ms'):
        values = [r['timings'][key] for r in records]
        result[key] = dict(count=len(values), median=float(np.median(values)), p95=float(np.percentile(values, 95)), mean=float(np.mean(values))) if values else None
    return result


def slices(records, threshold):
    counts, hits = Counter(), Counter()
    for record in records:
        matched, _, _ = match(record['person_gt'], record['person_predictions'], threshold)
        for j, box in enumerate(record['person_gt']):
            area = (box[2] - box[0]) * (box[3] - box[1]) / (record['width'] * record['height'])
            categories = ['all', 'small_box' if area < .01 else 'medium_box' if area < .15 else 'large_box']
            if box[0] <= .02 * record['width'] or box[2] >= .98 * record['width']:
                categories.append('image_edge')
            if len(record['person_gt']) >= 3:
                categories.append('three_or_more_people')
            for category in categories:
                counts[category] += 1
                hits[category] += j in matched
    return {key: dict(persons=n, tp=hits[key], fn=n - hits[key], recall=hits[key] / n) for key, n in counts.items()}


def run(args):
    import importlib.metadata
    import numpy as np
    from PIL import Image
    from ai_edge_litert.interpreter import Interpreter

    args.output.mkdir(parents=True, exist_ok=True)
    args.scratch.mkdir(parents=True, exist_ok=True)
    model_hash = sha(args.model.read_bytes())
    source_hashes = {str(p.relative_to(ROOT)).replace('\\', '/'): sha(p.read_bytes()) for p in [
        ROOT / 'lib/services/yolo_postprocessor.dart', ROOT / 'lib/services/yolo_preprocessor.dart',
        ROOT / 'tool/tz13_yolo_bridge.dart', Path(__file__),
    ]}
    signature = sha(json.dumps([model_hash, source_hashes, args.threads], sort_keys=True).encode())
    cache_file = args.scratch / 'predictions.jsonl'
    cached = {}
    if cache_file.exists():
        for line in cache_file.read_text(encoding='utf-8').splitlines():
            record = json.loads(line)
            if record['signature'] == signature:
                cached[record['image_id']] = record
    interpreter = Interpreter(model_path=str(args.model), num_threads=args.threads)
    interpreter.allocate_tensors()
    input_info, output_info = interpreter.get_input_details()[0], interpreter.get_output_details()[0]
    input_shape = list(map(int, input_info['shape']))
    output_shape = list(map(int, output_info['shape']))
    if input_shape not in ([1, 3, 320, 320], [1, 320, 320, 3]) or output_shape not in ([1, 29, 2100], [1, 2100, 29]):
        raise ValueError('Unexpected model shape')
    if input_info['dtype'] != np.float32 or output_info['dtype'] != np.float32:
        raise ValueError('Expected unchanged FP32 app model')
    interpreter.set_tensor(input_info['index'], np.full(input_shape, 114 / 255, dtype=np.float32))
    warmup_start = time.perf_counter_ns()
    for _ in range(5):
        interpreter.invoke()
    warmup_ms = (time.perf_counter_ns() - warmup_start) / 1e6
    bridge = DartBridge(args.bridge)
    raw_file, tensor_file, output_file = [args.scratch / name for name in ('transport.nv21', 'input.f32', 'output.f32')]
    all_records, inventory, missed = {}, {}, []
    fingerprint = {}
    lock = None
    try:
        with cache_file.open('a', encoding='utf-8') as cache:
            for split in ('valid', 'test'):
                paths = sorted(p for p in (args.dataset / split / 'images').iterdir() if p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp'))
                if args.limit:
                    paths = paths[:args.limit]
                records, class_counts, digest = [], Counter(), hashlib.sha256()
                for n, path in enumerate(paths, 1):
                    image_data = path.read_bytes()
                    label_data = (args.dataset / split / 'labels' / (path.stem + '.txt')).read_bytes()
                    content_hash, label_hash = sha(image_data), sha(label_data)
                    image_id = split + ':' + path.stem
                    digest.update((image_id + content_hash + label_hash).encode())
                    with Image.open(io.BytesIO(image_data)) as loaded:
                        rgb = loaded.convert('RGB')
                    width, height = rgb.size
                    ground_truth = labels(label_data, width, height)
                    class_counts.update(c for c, _ in ground_truth)
                    person_gt = [b for c, b in ground_truth if c == 3]
                    record = cached.get(image_id)
                    if record is None or record['image_sha256'] != content_hash or record['label_sha256'] != label_hash:
                        start = time.perf_counter_ns()
                        packed, stride = nv21(rgb)
                        transport_ms = (time.perf_counter_ns() - start) / 1e6
                        raw_file.write_bytes(packed)
                        geometry = bridge.call(op='prepare', input=str(raw_file), output=str(tensor_file), width=width, height=height, stride=stride, nhwc=input_shape[-1] == 3)
                        input_tensor = np.fromfile(tensor_file, dtype=np.float32).reshape(input_shape)
                        interpreter.set_tensor(input_info['index'], input_tensor)
                        start = time.perf_counter_ns()
                        interpreter.invoke()
                        inference_ms = (time.perf_counter_ns() - start) / 1e6
                        output = interpreter.get_tensor(output_info['index'])
                        output.tofile(output_file)
                        decoded = bridge.call(op='decode', input=str(output_file), shape=output_shape)
                        record = dict(signature=signature, image_id=image_id, image_sha256=content_hash, label_sha256=label_hash,
                                      width=width, height=height, person_gt=person_gt,
                                      person_predictions=[d for d in decoded['detections'] if d['class_name'] == 'Person'],
                                      decisions=decoded['decisions'], raw_person_evidence=raw_evidence(output, geometry, person_gt),
                                      timings=dict(transport_ms=transport_ms, preprocess_ms=geometry['preprocess_ms'], inference_ms=inference_ms, postprocess_ms=decoded['postprocess_ms']))
                        cache.write(json.dumps(record) + '\n')
                    records.append(record)
                    if n % 100 == 0 or n == len(paths):
                        cache.flush()
                        print(f'{split}: {n}/{len(paths)}', flush=True)
                all_records[split] = records
                fingerprint[split] = digest.hexdigest()
                inventory[split] = dict(images=len(records), person_images=sum(bool(r['person_gt']) for r in records), objects_by_class=dict(sorted(class_counts.items())), person_objects=class_counts[3])
                rows = [summary(records, threshold) for threshold in THRESHOLDS]
                if split == 'valid':
                    selected = select_validation_threshold(rows)
                    lock = dict(selected_threshold=selected, production_threshold=.60, rule='maximize recall with precision loss <= .02 and additional FP/image <= .01 versus .60', validation_fingerprint=fingerprint[split], validation_metrics=rows,
                                locked_before_test=True, test_used_for_selection=False, adoption='EXPERIMENT_ONLY_PENDING_ANNOTATED_TEMPORAL_VALIDATION')
                    (args.output / 'tz13_validation_lock.json').write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8')
                for threshold in THRESHOLDS:
                    for record in records:
                        _, fp, fn = match(record['person_gt'], record['person_predictions'], threshold)
                        for j in fn:
                            reason, confidence, candidate = missed_reason(record, j, threshold)
                            missed.append(dict(image_id=record['image_id'], ground_truth_index=j, threshold=threshold, class_id=3, confidence=confidence,
                                               candidate_index=candidate, track_id=None, reason=reason, result='FALSE_NEGATIVE_PERSON', warning_result='NOT_MEASURABLE_FROM_SINGLE_IMAGE'))
                        for prediction in fp:
                            missed.append(dict(image_id=record['image_id'], ground_truth_index=None, threshold=threshold, class_id=3, confidence=prediction['confidence'], track_id=None,
                                               reason='UNMATCHED_PERSON_PREDICTION', result='FALSE_POSITIVE_AGAINST_PROVIDED_LABELS', warning_result='NOT_MEASURABLE_FROM_SINGLE_IMAGE'))
    finally:
        bridge.close()
        # The image transport and tensors are scratch data, not diagnostic logs.
        for path in (raw_file, tensor_file, output_file):
            path.unlink(missing_ok=True)
    metrics = {split: [summary(records, t) for t in THRESHOLDS] for split, records in all_records.items()}
    fields = ['split', 'threshold', 'images', 'tp', 'fp', 'fn', 'precision', 'recall', 'f1', 'missed_pedestrians', 'fp_per_image', 'central_fp_objects', 'false_warning_count', 'false_warning_count_status']
    with (args.output / 'tz13_threshold_comparison.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for split, rows in metrics.items():
            for row in rows:
                writer.writerow(dict(split=split, **row))
    valid_hashes = {r['image_sha256'] for r in all_records['valid']}
    evaluation = dict(status='COMPLETED' if not args.limit else 'SMOKE_ONLY', model_sha256=model_hash, model_path='assets/models/yolo11n_rod.tflite', source_sha256=source_hashes,
                      runtime=dict(python=sys.version, platform=platform.platform(), machine=platform.machine(), processor=platform.processor(), threads=args.threads,
                                   packages={k: importlib.metadata.version(k) for k in ('ai-edge-litert', 'numpy', 'pillow', 'flatbuffers')}, input_shape=input_shape, output_shape=output_shape,
                                   warmup_runs=5, warmup_total_ms=warmup_ms, target='PC_CPU_NOT_ANDROID'),
                      dataset=dict(path=str(args.dataset), inventory=inventory, fingerprints=fingerprint, validation_test_duplicate_images=sum(r['image_sha256'] in valid_hashes for r in all_records['test']),
                                   annotated_video_sequences=0, person_age_annotations=False, occlusion_annotations=False, distance_annotations=False),
                      protocol=dict(matching_iou=.5, matching='score_ordered_one_to_one', ground_truth='YOLO boxes; polygon labels evaluated as their unchanged axis-aligned envelopes', preprocessing='real production Dart NV21 preprocessor, full-range BT.601 NV21 derived from real RGB photos',
                                    postprocessing='real production Dart decoder; confidence > .25, NMS .45, max 40', threshold_selection='validation only; lock written before any test inference',
                                    raw_images_persisted=False, production_threshold_changed=False, warning_precision_or_recall_measured=False),
                      threshold_metrics=metrics, validation_selection=lock,
                      slices={s: {str(t): slices(records, t) for t in THRESHOLDS} for s, records in all_records.items()},
                      host_timings={s: timings(records) for s, records in all_records.items()},
                      reasons_by_split_threshold={s: {str(t): dict(Counter(r['reason'] for r in missed if r['image_id'].startswith(s + ':') and r['threshold'] == t and r['result'] == 'FALSE_NEGATIVE_PERSON')) for t in THRESHOLDS} for s in all_records},
                      limitations=['Independent photos do not measure temporal confirmation, cooldown, queue expiry, actual spoken warnings or motion.',
                                   'No age, occlusion, physical distance or difficult-background annotations; box-size slices are proxies only.',
                                   'False positives are relative to provided annotations, which can be incomplete.',
                                   'PC LiteRT and reconstructed NV21 do not establish Android camera/runtime equivalence.'])
    (args.output / 'tz13_person_evaluation.json').write_text(json.dumps(evaluation, indent=2) + '\n', encoding='utf-8')
    (args.output / 'tz13_missed_detections.json').write_text(json.dumps(dict(scope='REAL_TFLITE_STILL_IMAGE_EVALUATION', matching_iou=.5, records=missed), indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(inventory=inventory, selection=lock['selected_threshold'], metrics=metrics)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path.home() / '.cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset/versions/4/ROD-Dataset/dataset')
    parser.add_argument('--model', type=Path, default=ROOT / 'assets/models/yolo11n_rod.tflite')
    parser.add_argument('--bridge', type=Path, default=ROOT / '.codex-tmp/tz13_yolo_bridge.exe')
    parser.add_argument('--scratch', type=Path, default=ROOT / '.codex-tmp/tz13_evaluation')
    parser.add_argument('--output', type=Path, default=ROOT / 'docs')
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--limit', type=int, default=0, help='Smoke test only; never report as full evaluation')
    run(parser.parse_args())


if __name__ == '__main__':
    main()
