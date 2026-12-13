"""Tally of the independent check of the 50 answers by three people (2026-12-12).

Inputs: friends/vlm_check_*.json (exported by friends_review.html: blind, one
mark per spoken sentence) and summary.json (the author's check). Marks are
counted as given: a note never changes a mark. "unsure" is not an error.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/human50/friends_tally.py
"""
import itertools
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def fleiss(rows):
    """Fleiss' kappa; rows = one list of marks per sentence."""
    n, r = len(rows), len(rows[0])
    cats = {m for row in rows for m in row}
    observed = sum((sum(row.count(c) ** 2 for c in cats) - r) / (r * (r - 1)) for row in rows) / n
    chance = sum((sum(row.count(c) for row in rows) / (n * r)) ** 2 for c in cats)
    return round((observed - chance) / (1 - chance), 3)


answers = load(HERE / 'answers.json')
author = {(e['n'], e['sentence']) for e in load(HERE / 'summary.json')['errors']}
marks = {}  # (answer, sentence) -> {annotator: sentence record}
for path in sorted((HERE / 'friends').glob('vlm_check_*.json')):
    data = load(path)
    assert [i['n'] for i in data['items']] == [a['n'] for a in answers]
    for item, answer in zip(data['items'], answers):
        assert [s['text'] for s in item['sentences']] == answer['kept'], (path.name, item['n'])
        for s in item['sentences']:
            marks.setdefault((item['n'], s['i']), {})[data['annotator']] = s
people = sorted(next(iter(marks.values())))
assert all(sorted(m) == people for m in marks.values()) and len(marks) == 141


def errs(key):
    return sum(s['mark'] == 'err' for s in marks[key].values())


def summary(keys):
    keys = sorted(keys)
    return {'wrong_sentences': len(keys), 'answers_with_error': len({n for n, _ in keys}), 'sentences': keys}


report = {
    'unit': 'spoken sentence (141 in 50 answers); blind check, marks as given',
    'annotators': {p: {**{m: sum(v[p]['mark'] == m for v in marks.values()) for m in ('ok', 'err', 'unsure')},
                       'answers_with_error': len({k[0] for k, v in marks.items() if v[p]['mark'] == 'err'})}
                   for p in people},
    'all_three_ok': sum(all(s['mark'] == 'ok' for s in v.values()) for v in marks.values()),
    'fleiss_kappa_3_marks': fleiss([[v[p]['mark'] for p in people] for v in marks.values()]),
    'fleiss_kappa_err_vs_rest': fleiss([[v[p]['mark'] == 'err' for p in people] for v in marks.values()]),
    'fleiss_kappa_ok_vs_rest': fleiss([[v[p]['mark'] == 'ok' for p in people] for v in marks.values()]),
    'pairwise_same_mark': {f'{a} / {b}': round(sum(v[a]['mark'] == v[b]['mark'] for v in marks.values()) / len(marks), 3)
                           for a, b in itertools.combinations(people, 2)},
    'error_by_2_of_3': summary(k for k in marks if errs(k) >= 2),
    'error_by_2_of_4_with_author': summary(k for k in marks if errs(k) + (k in author) >= 2),
    'error_by_anyone_of_4': summary(k for k in marks if errs(k) + (k in author) >= 1),
    'author_errors_no_friend_marked': sorted(k for k in author if errs(k) == 0),
    'disputed': [{'n': n, 'sentence': i, 'author': 'err' if (n, i) in author else 'ok',
                  'text': next(iter(v.values()))['text'],
                  'marks': {p: [s['mark'], s['type'], s['note']] for p, s in v.items()}}
                 for (n, i), v in sorted(marks.items())
                 if (n, i) in author or any(s['mark'] != 'ok' for s in v.values())],
}
(HERE / 'friends_summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
print(json.dumps({k: v for k, v in report.items() if k != 'disputed'}, ensure_ascii=False, indent=1))
