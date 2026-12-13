"""SIST2027_статья_RU_v4.docx from SIST2027_статья_RU_v3.docx (re-runnable; v3 is not changed).

    python results/review_fixes_v4/article_v4_edits.py <v3.docx> <v4.docx>

Third review round (2026-12-11). Every (old, new) pair below is one edit; text is
replaced inside one paragraph across runs and takes the formatting of the run
where the old text starts (same code as article_v3_edits.py). Facts behind the
new text: results/review_fixes_v4/checks.json (checks.py) and README.md there.
"""
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'review_fixes_v3'))
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402

EDITS = [
    # 1. Data: the 50 validation images of the author's check (experiments/vlm_hallucination/human50/run.py:
    #    every 69-th file of the sorted validation list without the 60 of the filter bench). The old "4
    #    затемнённых или размытых" were synthetic copies of the old 20 (tool/qwen_prepare_quality.py); the 50
    #    are unmodified photos and no criterion for naturally dark or blurred photos exists, so no count.
    ('Для проверки VLM отобраны 20 тестовых изображений ROD, из них 4 затемнённых или размытых.',
     'Для проверки VLM отобраны 50 валидационных изображений ROD, равномерно по списку файлов.'),
    # 3. VLM errors: the side error is a spatial one; three wrong sentences come first
    #    (results/review_fixes_v3/human50_check.json: wrong_in_first_sentence = 3; 0.87 s = first sentence ready,
    #    the next sentence of the same paragraph)
    ('(три — первые в ответе): выдуманный предмет (3), помещение вместо улицы, сторона, материал и расположение.',
     '(три — первые, готовые через 0,87 с): выдуманный предмет (3), помещение вместо улицы, '
     'сторона (пространственная ошибка — опасный для навигации тип), материал и расположение.'),
    # 4. Depth: one sentence, "модель" instead of the ambiguous "она"
    ('(AbsRel 0,62 против 0,18 на NYU). Однако в диапазоне 0,5–1 м она завышала расстояние на 0,46 м,',
     '(AbsRel 0,62 против 0,18 на NYU), а в диапазоне 0,5–1 м модель завышала расстояние на 0,46 м,'),
    # 5. Filter: why the 'meta' rule exists (assets/config/vlm_filter_rules.json, its _comment; hits in
    #    checks.json: «Детектор препятствий может ошибаться…», «на переднем бампере виден детектор препятствий»)
    ('числовые расстояния и пересказ подсказок детектора.',
     'числовые расстояния и пересказ подсказок детектора (модель переносит служебный текст вопроса в описание).'),
    # 2 + 5. How the rules were tuned (user's go-ahead 2026-12-11): the 50 images share no file, SHA-256 or
    #    pHash (<= 8 bits) with the 60, but the 'meta' patterns also came from the 50 answers, and the test
    #    answers were looked at (results/review_fixes/README.md section 3; checks.json overlap, meta_rule)
    ('Правила проверки подбирались на 60 валидационных изображениях.',
     'Правила проверки подбирались на 60 валидационных изображениях, правило пересказа подсказки — также на 50 '
     'проверенных, с просмотром ответов теста.'),
    # 6. 70 vs 58: the same three walks; 70 objects in the safety loop's warnings (the "7 из 70" earlier in
    #    the paragraph), 58 of them spoken (checks.json objects_70_58; results/review_fixes/time_to_warning.json)
    ('(p90 2,5 с; 58 объектов)', '(p90 2,5 с; озвучены 58 из 70 объектов)'),
    # 7. Variant C: why it is off by default (assets/config/safety_thresholds.json: geo.strategy = "threshold")
    ('56 % из них не подтвердились в следующем кадре против 42 % без адаптации.',
     '56 % из них не подтвердились в следующем кадре против 42 % без адаптации. Лишние предупреждения '
     'перегружают пользователя, поэтому этот вариант по умолчанию выключен.'),
    # Space: v4 must stay at 6 pages (the edits above added ~5 lines in section IV and pushed the last reference
    # onto page 7, with the whole conclusion on page 6). Short cuts in IV.C and IV.D, each reversible: a
    # repeated phrase, an obvious word, a metre conversion, the p90 of a 0.03 ms check and the reason the maps
    # were missing (the limitations still say that no map data came in).
    ('На очищенной тестовой выборке mAP50 составил 0,855,', 'На этой выборке mAP50 составил 0,855,'),
    ('Журнал приложения хранит для каждого кадра', 'Журнал хранит для каждого кадра'),
    ('(медиана 0,36 с, или 0,5 м)', '(медиана 0,36 с)'),
    ('Данные карт телефон не получал (в сборке не был задан ключ сервера), и все',
     'Данные карт телефон не получал, и все'),
    ('занимает 0,03 мс (p90 0,07 мс).', 'занимает 0,03 мс.'),
]


def main(src, dst):
    zin = zipfile.ZipFile(src)
    x = zin.read('word/document.xml').decode('utf-8')
    for old, new in EDITS:
        hits = [p for p in P_RE.findall(x) if old in para_text(p)]
        assert len(hits) == 1, (len(hits), old[:80])
        assert para_text(hits[0]).count(old) == 1, old[:80]
        x = x.replace(hits[0], replace_in_para(hits[0], old, new), 1)
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = x.encode('utf-8') if item.filename == 'word/document.xml' else zin.read(item.filename)
            zout.writestr(item, data)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
