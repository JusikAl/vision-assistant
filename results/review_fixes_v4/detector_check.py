"""review/detector_check.md: the 4 sentences the detector check removed on the 20 review images, for the
author's own check (the article now says «по оценке ИИ-ассистента»).

    python results/review_fixes_v4/detector_check.py

Inputs: results/review_fixes/grounding_removals.csv (set review20), the run in
experiments/vlm_hallucination/review20_current/ (responses.jsonl, detections.json,
review.json = the AI verdicts) and docs/qwen3_vl_quality_manifest.json (source file
and variant of each image). Images: results/review_fixes/hallucination20/images/imgNN.jpg,
checked against the manifest's SHA-256. The removals are recomputed with the current
filter rules to show they still happen.
"""
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import vlm_answer_filter as answer_filter  # noqa: E402

RUN = ROOT / 'experiments/vlm_hallucination/review20_current'
IMAGES = ROOT / 'results/review_fixes/hallucination20/images'
OUT = ROOT / 'review/detector_check.md'


def main() -> int:
    rows = [r for r in csv.DictReader(open(ROOT / 'results/review_fixes/grounding_removals.csv', encoding='utf-8-sig'))
            if r['set'] == 'review20']
    assert len(rows) == 4, len(rows)
    responses = {r['image']: r for r in map(json.loads, (RUN / 'responses.jsonl').read_text(encoding='utf-8').splitlines())}
    detections = json.loads((RUN / 'detections.json').read_text(encoding='utf-8'))
    verdicts = {r['image_id']: r['findings'] for r in json.loads((RUN / 'review.json').read_text(encoding='utf-8'))['reviews']}
    manifest = {m['id']: m for m in json.loads((ROOT / 'docs/qwen3_vl_quality_manifest.json').read_text(encoding='utf-8'))}
    rules = answer_filter.load_rules()
    # every grounding removal on the 20 with the current rules must be one of the 4 rows
    now_all = [(img, s) for img, r in responses.items()
               for s, rule in answer_filter.clean(r['served'], 'describe', rules, evidence=set(r['evidence'])).dropped
               if rule.startswith('grounding')]
    assert sorted(now_all) == sorted((r['image'], r['sentence']) for r in rows), now_all

    lines = [
        '# Проверка по детектору: 4 удалённых предложения (для проверки автором)',
        '',
        'В статье (v3 и v4, раздел IV.E): «на 20 других снимках, по оценке ИИ-ассистента, она убрала 4 верных '
        'предложения о людях, не найденных детектором, и ни одной галлюцинации». Ниже все предложения, которые '
        'проверка по детектору удалила на этих 20 снимках; других удалений там не было. Вердикт «верное» поставил '
        'ИИ-ассистент по снимку (`experiments/vlm_hallucination/review20_current/review.json`), человек их не '
        'проверял. Если какое-то из них неверно (людей на снимке нет), фраза в статье изменится: проверка '
        'убрала бы галлюцинацию.',
        '',
        'Что важно знать перед проверкой:',
        '- Снимок 20 — это снимок 11, искусственно размытый (Gaussian blur 9, `tool/qwen_prepare_quality.py`). '
        'Значит, 3 из 4 предложений относятся к одной сцене.',
        '- В разметке ROD людей нет ни на одном из трёх снимков (строка «разметка ROD»), но разметка ROD неполная, '
        'поэтому решает только сам снимок.',
        '- «Детектор телефона» и «сервер» — что нашли детекторы, по которым идёт проверка (порог 0,10); подсказка '
        'в вопросе была только у снимка 3. Человека не нашёл ни один детектор, поэтому предложения удалены правилом '
        '`grounding_person`.',
        '',
        'Отметьте для каждого предложения: **верно** (на снимке есть люди, как сказано), **неверно** или **спорно**.',
        '',
    ]
    for k, row in enumerate(rows, 1):
        n = int(row['image_no'])
        item = manifest[n]
        image = IMAGES / f'img{n:02d}.jpg'
        assert hashlib.sha256(image.read_bytes()).hexdigest() == item['sha256'], image
        r = responses[row['image']]
        det = detections[row['image']]
        now = answer_filter.clean(r['served'], 'describe', rules, evidence=set(r['evidence']))
        still = any(row['sentence'] == s for s, _ in now.dropped)
        spoken = answer_filter.sentences(r['served'])
        variant = {'original': 'оригинал', 'blur': 'размытая копия снимка 11', 'dark': 'затемнённая копия'}[item['variant']]
        lines += [
            f'## {k}. Снимок {n}, предложение {row["sentence_no"]}',
            '',
            f'![снимок {n}](../results/review_fixes/hallucination20/images/img{n:02d}.jpg)',
            '',
            f'- Файл: `img{n:02d}.jpg` = `{row["image"]}`, источник ROD test `{item["source"]}` ({variant}).',
            f'- Вопрос модели: «{r["question"]}»',
            f'- Детектор телефона: ' + (', '.join(f'{d["class"]} {d["confidence"]:.2f}' for d in det['phone']) or 'ничего')
            + f'; сервер: {", ".join(det["server"]) or "ничего"}; разметка ROD: {", ".join(det["truth"]) or "нет"}.',
            '- Ответ модели целиком (удалённое предложение выделено):',
            '',
        ]
        lines += [f'  {i}. ' + (f'**{s}**' if s == row['sentence'] else s) for i, s in enumerate(spoken, 1)]
        lines += [
            '',
            f'- Правило: `{row["rule"]}` (класс «{row["unsupported"]}» не подтверждён детектором). '
            f'Текущие правила фильтра это предложение {"тоже удаляют" if still else "уже НЕ удаляют"}.',
            f'- Оценка ИИ-ассистента: «{verdicts[n][0]["note"]}».',
            '- **Проверка автора:** [ ] верно  [ ] неверно  [ ] спорно. Комментарий: ',
            '',
        ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text('\n'.join(lines), encoding='utf-8')
    print('written', OUT.relative_to(ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
