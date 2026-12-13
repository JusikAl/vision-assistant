"""Tally of the author's check of 50 Qwen3-VL descriptions (2026-12-11) for the article.

    python results/review_fixes_v3/human50_check.py --out results/review_fixes_v3/human50_check.json

Inputs: experiments/vlm_hallucination/human50/answers.json (the run: 50 ROD
validation images, the app's question with detector hints, 256 image tokens,
server filter with the three-sentence limit) and marks.json (one of the
authors marked each spoken answer "ok" or "err" in review.html, with a note).
One person, not blind (the page showed the hints and the removed sentences),
whole answers. The error type of each "err" answer is read from the author's
note, quoted below; the wrong sentence is located in the spoken text.

The spoken text is also re-filtered with the current rules (assets/config/
vlm_filter_rules.json) to show that the tally holds for them: rules added after
the check may only remove more sentences, and none of the wrong ones.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import vlm_answer_filter as answer_filter  # noqa: E402

RUN = ROOT / 'experiments' / 'vlm_hallucination' / 'human50'

# n -> (type, a unique part of the wrong sentence, the author's note)
ERRORS = {
    9: ('invented object', 'светлой мебели или шкафа',
        'На стене справа видна часть светлой мебели или шкафа -> Вот это ошибка'),
    20: ('invented object', 'часть другого автомобиля', '... -> машины то нет другой'),
    35: ('invented object', 'стоит телефон', 'Слева от стола стоит телефон. -> ай ай ай ...'),
    12: ('indoor instead of outdoor', 'дерево в помещении', 'На снимке видно дерево в помещении -> оно на улице'),
    22: ('side', 'а справа — густой лес', '... -> с двух сторон лес'),
    38: ('material', 'деревянный столб', '... больше выглядит как металлический. Только в материале не правильно сказал'),
    29: ('placement (perspective)', 'закреплённый в стене',
         'На снимке виден люк, закреплённый в стене -> Эту вещь тоже тяжело будет даже человеку обозначить'),
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    rows = {r['n']: r for r in json.loads((RUN / 'answers.json').read_text(encoding='utf-8'))}
    marks = {int(k): v for k, v in json.loads((RUN / 'marks.json').read_text(encoding='utf-8')).items()}
    assert sorted(rows) == sorted(marks) == list(range(1, 51))
    err = sorted(n for n, m in marks.items() if m.get('v') == 'err')
    ok = sorted(n for n, m in marks.items() if m.get('v') == 'ok')
    assert len(err) + len(ok) == 50 and sorted(ERRORS) == err, (err, sorted(ERRORS))

    rules = answer_filter.load_rules()
    errors, removed_now = [], []
    for n in err:
        kind, part, note = ERRORS[n]
        spoken = rows[n]['kept']
        position = next(k for k, s in enumerate(spoken, 1) if part in s)
        assert sum(part in s for s in spoken) == 1
        errors.append({'n': n, 'image': rows[n]['image'], 'type': kind, 'sentence_position': position,
                       'sentence': spoken[position - 1], 'note': note})
    for n, r in sorted(rows.items()):
        current = answer_filter.clean(' '.join(r['kept']), 'describe', rules, set(r['evidence']))
        for sentence, rule in current.dropped:
            removed_now.append({'n': n, 'mark': marks[n]['v'], 'rule': rule, 'sentence': sentence})
    wrong = {e['sentence'] for e in errors}
    assert not any(x['sentence'] in wrong for x in removed_now), 'a wrong sentence is removed by the current rules'

    types = {}
    for e in errors:
        types[e['type']] = types.get(e['type'], 0) + 1
    report = {
        'reviewer': 'one of the authors, 2026-12-11, review.html; not blind (hints and removed sentences shown); '
                    'no second annotator',
        'images': 'ROD validation, 50 images not among the 60 of experiments/vlm_hallucination/valid',
        'unit': 'whole spoken answer (after the server filter: rules, detector check, at most three sentences)',
        'answers': 50, 'correct': len(ok), 'with_error': len(err),
        'spoken_sentences': sum(len(r['kept']) for r in rows.values()),
        'wrong_sentences': len(errors),
        'wrong_in_first_sentence': sum(e['sentence_position'] == 1 for e in errors),
        'error_types': types,
        'errors': errors,
        'removed_by_current_rules': removed_now,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('answers', 'correct', 'with_error', 'spoken_sentences', 'wrong_sentences',
                                             'wrong_in_first_sentence', 'error_types')}, ensure_ascii=False))
    print('removed by current rules:', [(x['n'], x['mark'], x['rule']) for x in removed_now])
    return 0


if __name__ == '__main__':
    sys.exit(main())
