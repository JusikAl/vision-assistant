"""What can be compared without a human: speed, memory, length, cut answers,
loops, what the filter removes. Correctness needs the marks of review.html.

    python experiments/vlm_hallucination/qwen35/compare.py
"""
import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
load = lambda p: json.loads(p.read_text(encoding='utf-8'))  # noqa: E731
report = {}
for key in ('old', 'new'):
    rows, run = load(HERE / f'{key}.json'), load(HERE / f'{key}_run.json')
    assert [r['n'] for r in rows] == list(range(1, 51))
    sentences = [s for r in rows for s in r['kept']]
    dropped = Counter(rule for r in rows for _, rule in r['dropped'])
    report[key] = {
        'model': run['model'], 'latency_ms': run['latency_ms'], 'prompt_ms': run['prompt_ms_median'],
        'answer_ms': run['answer_ms_median'], 'answer_tokens': run['answer_tokens_median'],
        'gpu_peak_mib': run['gpu_mib']['peak'], 'errors': run['errors'],
        'cut_by_token_limit': sum(r['stop_reason'] == 'length' for r in rows),
        'loops': sum(bool(bench.loops(r['raw'])) for r in rows),
        'nothing_left_to_say': sum(not r['kept'] for r in rows),
        'spoken_sentences': len(sentences),
        'spoken_chars_median': statistics.median(len(r['spoken'] or '') for r in rows),
        'one_sentence_answers': sum(len(r['kept']) == 1 for r in rows),
        'dropped': dict(dropped.most_common()),
        'not_russian_letters': sum(bool(re.search(r'[^\W\d_а-яёА-ЯЁ]', s)) for s in sentences),
        'thinking_leak': sum('think' in r['raw'].lower() for r in rows),
    }
saved = {r['n']: r['raw'] for r in load(HERE.parent / 'human50/answers.json')}
report['old_same_as_2026_12_11'] = sum(saved[r['n']] == r['raw'] for r in load(HERE / 'old.json'))
(HERE / 'compare.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
print(json.dumps(report, ensure_ascii=False, indent=1))
