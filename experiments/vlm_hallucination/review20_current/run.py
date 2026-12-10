"""Current scene-description setup (bench config v2) on the 20 review images."""
import argparse, json, shutil, sys
from pathlib import Path
ROOT = Path('D:/Dart/flutter/camera')
sys.path.insert(0, str(ROOT / 'tool'))
import vlm_hallucination_bench as bench
import vlm_answer_filter as answer_filter

Q = Path(sys.argv[1])
NAMES = bench.safety_config  # noqa
manifest = json.loads((Q / 'docs' / 'qwen3_vl_quality_manifest.json').read_text(encoding='utf-8'))
CLASS = ['Bike', 'Building', 'Car', 'Person', 'Stairs', 'Traffic sign', 'Electrical Pole', 'Road', 'Motorcycle', 'Dustbin', 'Dog', 'Manhole', 'Tree', 'Guard rail', 'Pedestrian crosswalk', 'Truck', 'Bus', 'Bench', 'Traffic Cone', 'Fire hydrant', 'Traffic Barrel', 'Plant Pot', 'Electrical Box', 'Chair', 'Bicycle Rack']
ds = Q / 'ds'
for sub in ('images', 'labels'):
    (ds / 'q20' / sub).mkdir(parents=True, exist_ok=True)
for item in manifest:
    name = Path(item['path']).name
    shutil.copy(Q / 'images' / name, ds / 'q20' / 'images' / name)
    lines = [' '.join(str(v) for v in [CLASS.index(a['object']), *a['bbox_normalized_xywh']]) for a in item['annotations']]
    (ds / 'q20' / 'labels' / (Path(name).stem + '.txt')).write_text('\n'.join(lines) + '\n')
args = argparse.Namespace(split='q20', dataset=ds, out=Q / 'out', configs=['v2'], images=20,
                          phone_model=ROOT / 'assets/models/yolo11n_rod.tflite', server_model=ROOT / 'backend/models/yolo11n_rod.pt')
bench.collect(args)
rules = answer_filter.load_rules()
out = []
for r in bench.load(Q / 'out' / 'q20' / 'responses.jsonl'):
    a = bench.analyse(r, rules)
    g = answer_filter.clean(r.get('served') or '', bench.TASK, rules, evidence=set(r['evidence']))
    out.append({'id': r['image_index'] + 1, 'image': r['image'], 'hints': r['hints'], 'evidence': r['evidence'],
                'served': r['served'], 'spoken': answer_filter.spoken(g, bench.TASK, rules), 'dropped': g.dropped,
                'loop': a['loop'], 'cut': a['cut'], 'error': r['error'], 'latency_ms': r['latency_ms'], 'engine': r.get('engine'),
                'image_tokens': r.get('image_tokens'), 'presence_penalty': r.get('presence_penalty'), 'temperature': r.get('temperature')})
(Q / 'answers.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
print('done', len(out))
