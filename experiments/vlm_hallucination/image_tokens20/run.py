"""The 20 review images with 256 (a repeat, to see run-to-run spread), 512
and 1024 image tokens; everything else as in review20_current (bench config
v2: llama.cpp, qwen3-vl:2b-instruct, prompt v2, presence penalty 1.5,
temperature 0.15, detector hints >= 0.5, the same cached detections).

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/image_tokens20/run.py

Writes out/q20/responses.jsonl (resumable) and answers.json: raw answer,
what the phone would speak with the current filter rules (3-sentence limit
and grounding), dropped sentences, tokens and timings.
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402
import vlm_answer_filter as answer_filter  # noqa: E402

bench.CONFIGS['v2_1024'] = {**bench.CONFIGS['v2'], 'image_tokens': 1024}
CONFIGS = ['v2', 'v2_512', 'v2_1024']

manifest = json.loads((ROOT / 'docs' / 'qwen3_vl_quality_manifest.json').read_text(encoding='utf-8'))
CLASS = ['Bike', 'Building', 'Car', 'Person', 'Stairs', 'Traffic sign', 'Electrical Pole', 'Road', 'Motorcycle',
         'Dustbin', 'Dog', 'Manhole', 'Tree', 'Guard rail', 'Pedestrian crosswalk', 'Truck', 'Bus', 'Bench',
         'Traffic Cone', 'Fire hydrant', 'Traffic Barrel', 'Plant Pot', 'Electrical Box', 'Chair', 'Bicycle Rack']
ds = HERE / 'ds'
for sub in ('images', 'labels'):
    (ds / 'q20' / sub).mkdir(parents=True, exist_ok=True)
source = ROOT / 'results' / 'review_fixes' / 'hallucination20' / 'images'
for item in manifest:
    name = Path(item['path']).name
    image = source / f"img{item['id']:02d}.jpg"
    if hashlib.sha256(image.read_bytes()).hexdigest() != item['sha256']:
        raise SystemExit(f'{image}: sha256 differs from the manifest')
    shutil.copy(image, ds / 'q20' / 'images' / name)
    lines = [' '.join(str(v) for v in [CLASS.index(a['object']), *a['bbox_normalized_xywh']]) for a in item['annotations']]
    (ds / 'q20' / 'labels' / (Path(name).stem + '.txt')).write_text('\n'.join(lines) + '\n')
out = HERE / 'out'
(out / 'q20').mkdir(parents=True, exist_ok=True)
cache = out / 'q20' / 'detections.json'
if not cache.is_file():  # the same detector data and hints as review20_current
    shutil.copy(ROOT / 'experiments' / 'vlm_hallucination' / 'review20_current' / 'detections.json', cache)

args = argparse.Namespace(split='q20', dataset=ds, out=out, configs=CONFIGS, images=20,
                          phone_model=ROOT / 'assets/models/yolo11n_rod.tflite',
                          server_model=ROOT / 'backend/models/yolo11n_rod.pt')
bench.collect(args)
rules = answer_filter.load_rules()
rows = []
for r in bench.load(out / 'q20' / 'responses.jsonl'):
    g = answer_filter.clean(r.get('served') or '', bench.TASK, rules, evidence=set(r['evidence']))
    rows.append({'config': r['config'], 'id': r['image_index'] + 1, 'image': r['image'], 'hints': r['hints'],
                 'raw': r['raw'], 'spoken': answer_filter.spoken(g, bench.TASK, rules), 'dropped': g.dropped,
                 'error': r['error'], 'latency_ms': r['latency_ms'], 'image_tokens': r.get('image_tokens'),
                 'timings': r.get('timings')})
(HERE / 'answers.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
print('done', len(rows))
