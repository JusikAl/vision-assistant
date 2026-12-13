"""50 new ROD validation images through the current scene-description setup,
for the user's own check of every answer.

Setup = the server default on 2026-12-11: bench config v2 (llama.cpp,
qwen3-vl:2b-instruct, 256 image tokens, prompt v2, presence penalty 1.5,
temperature 0.15, detector hints >= 0.5), then the current filter rules
(3-sentence limit, grounding against the phone's and the server's detector).

Images: the validation split without the 60 images of the hallucination bench
(experiments/vlm_hallucination/valid/images.txt), every k-th by name with an
offset of half a step, so they are spread over the split and new to every
earlier run. Validation, not test: what the user finds here may be used to
change the prompt or the rules.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/human50/run.py

Writes out/valid/{images.txt,detections.json,responses.jsonl} (resumable)
and answers.json.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402
import vlm_answer_filter as answer_filter  # noqa: E402

COUNT = 50
used = set((ROOT / 'experiments/vlm_hallucination/valid/images.txt').read_text(encoding='utf-8').split())
folder = bench.DEFAULT_DATASET / 'valid' / 'images'
names = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in {'.jpg', '.jpeg', '.png'} and p.name not in used)
step = len(names) // COUNT
IMAGES = names[step // 2::step][:COUNT]
assert len(IMAGES) == COUNT and not used & set(IMAGES)
bench.choose_images = lambda args: IMAGES

args = argparse.Namespace(split='valid', dataset=bench.DEFAULT_DATASET, out=HERE / 'out', configs=['v2'], images=COUNT,
                          phone_model=ROOT / 'assets/models/yolo11n_rod.tflite',
                          server_model=ROOT / 'backend/models/yolo11n_rod.pt')
bench.collect(args)
rules = answer_filter.load_rules()
rows = []
for r in bench.load(HERE / 'out' / 'valid' / 'responses.jsonl'):
    g = answer_filter.clean(r.get('served') or '', bench.TASK, rules, evidence=set(r['evidence']))
    rows.append({'n': r['image_index'] + 1, 'image': r['image'], 'hints': r['hints'], 'evidence': r['evidence'],
                 'truth': r['truth'], 'raw': r['raw'], 'kept': g.kept, 'dropped': g.dropped,
                 'spoken': answer_filter.spoken(g, bench.TASK, rules), 'error': r['error'],
                 'latency_ms': r['latency_ms'], 'timings': r.get('timings')})
rows.sort(key=lambda row: row['n'])
(HERE / 'answers.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
print('done', len(rows))
