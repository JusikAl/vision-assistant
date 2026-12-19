"""Marks of review.html + key.json -> errors per model.

    python experiments/vlm_hallucination/qwen35/tally.py <qwen35_marks_name.json>

Paired by photo (exact McNemar). A missing mark is an error of the input, not
"correct": the script refuses unfinished marks unless --partial is given.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'tool'))


def tally(marks, key, rows, partial=False):
    from vlm_hallucination_bench import mcnemar
    assert marks['version'] == key['version'], 'marks of another page'
    result = {m: {'answers': 0, 'answers_with_error': 0, 'sentences': 0, 'wrong': 0, 'unsure': 0,
                  'missed_important': 0, 'more_useful': 0} for m in ('old', 'new')}
    same = 0
    places_picked = {'1': 0, '2': 0}
    second = {'old': 0, 'new': 0}  # which model stood second where a choice was made
    wrong = {}
    discordant = {'old': 0, 'new': 0}
    for n, places in key['photos'].items():
        bad, counted = {}, True
        for place, model in places.items():
            ids = [f'{n}.{place}.{i}' for i in range(1, len(rows[model][int(n) - 1]['kept']) + 1)]
            values = [marks['marks'].get(i) for i in ids]
            if None in values:
                if not partial:
                    raise SystemExit(f'photo {n}: not every sentence is marked (use --partial)')
                counted = False
                continue
            r = result[model]
            r['answers'] += 1
            r['sentences'] += len(values)
            r['wrong'] += values.count('err')
            r['unsure'] += values.count('unsure')
            bad[model] = 'err' in values
            r['answers_with_error'] += bad[model]
            r['missed_important'] += bool(marks['miss'].get(f'{n}.{place}'))
            wrong.setdefault(model, []).extend(
                {'n': int(n), 'text': rows[model][int(n) - 1]['kept'][j], 'note': marks['notes'].get(ids[j], '')}
                for j, v in enumerate(values) if v == 'err')
        if counted and bad['old'] != bad['new']:
            discordant['old' if bad['old'] else 'new'] += 1
        pick = marks['pick'].get(n)
        if pick == 'same':
            same += 1
        elif pick:
            result[places[pick]]['more_useful'] += 1
            places_picked[pick] += 1
            second[places['2']] += 1
    return {'annotator': marks['annotator'], 'models': result, 'equally_useful': same,
            # Far from even: the choice followed the place on the page, not the model.
            'picked_place': places_picked, 'stood_second': second,
            'error_only_in': discordant, 'mcnemar_p': mcnemar(discordant['old'], discordant['new']), 'wrong': wrong}


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    read = lambda p: json.loads(Path(p).read_text(encoding='utf-8'))  # noqa: E731
    files = [a for a in sys.argv[1:] if not a.startswith('--')]
    out = tally(read(files[0]), read(HERE / 'key.json'), {m: read(HERE / f'{m}.json') for m in ('old', 'new')},
                '--partial' in sys.argv)
    Path(files[0]).with_name('tally.json').write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(out, ensure_ascii=False, indent=1))
