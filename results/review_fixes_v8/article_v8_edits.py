"""SIST2027_статья_RU_v8_6стр.docx from SIST2027_статья_RU_v7_6стр.docx (re-runnable; v7 is not changed).

    python results/review_fixes_v8/article_v8_edits.py <v7.docx> <v8.docx>

Adds the two walks of 2026-12-12 whose map zones were restored after the walk
(the user's go-ahead 2026-12-12). Every (old, new) pair is one edit, applied as
in article_v3_edits.py: inside one paragraph, with the formatting of the run
where the old text starts. Numbers: results/review_fixes_v8/field_zones.json.

The last three edits add the check of the same 50 descriptions by three more
people (user's go-ahead 2026-12-12; blind form friends_review.html). Numbers:
experiments/vlm_hallucination/human50/friends_summary.json (friends_tally.py),
marks counted as given, "unsure" is not an error.
"""
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'review_fixes_v3'))
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402

EDITS = [
    # IV.D: the result itself (walks_with_zones: in_zone_share 0.953, B and C against A)
    ('т. е. 1,7 м (p90 3,5 м) при 1,4 м/с. Из 120 ответов',
     'т. е. 1,7 м (p90 3,5 м) при 1,4 м/с. В двух других прогулках (439 и 356 с, 1 909 кадров) зоны восстановлены '
     'после записи по OpenStreetMap, и 95 % кадров отнесены к проезжей части или переходу. Снижение порога не '
     'ускорило предупреждение ни для одного из 81 объекта и не добавило новых, а подтверждение первым кадром '
     'ускорило его для 5 и добавило 41 объект, из которых ни один из 38 проверяемых не подтвердился в следующем '
     'кадре. Из 120 ответов'),
    # Field logs are now six; both new ones are inside the ranges given next (all_logs: 287 and 242 ms,
    # 2.2 and 2.7 results/s)
    ('в секунду в лаборатории и в 3 из 4 полевых записей.', 'в секунду в лаборатории и в 5 из 6 полевых записей.'),
    ('в трёх из четырёх полевых записей — 212–317 мс', 'в пяти из шести полевых записей — 212–317 мс'),
    # IV.F: what is still missing
    ('полевые записи не размечены, и данные карт в них не поступали;',
     'полевые записи не размечены, а зоны в двух прогулках восстановлены по карте позже;'),
    # V: "upper bound" no longer covers everything that was checked
    ('Геоконтекстная адаптация пока проверена только проигрыванием журналов (верхняя оценка); её эффект предстоит '
     'измерить на записях с реальными зонами.',
     'Геоконтекстная адаптация пока проверена только проигрыванием журналов: в двух прогулках с зонами по '
     'OpenStreetMap снижение порога не дало выигрыша, а подтверждение первым кадром добавило в основном '
     'неподтверждённые объекты; её эффект предстоит измерить на размеченных записях.'),
    # III.E: who checked the descriptions and how (two of the three are co-authors: the user, 2026-12-12)
    ('не более трёх предложений) проверил по снимку один из авторов.',
     'не более трёх предложений) проверил по снимку один из авторов, а затем вслепую, по предложениям, — ещё '
     'два автора и один человек не из авторов.'),
    # IV.E: error_by_2_of_3 = 5 answers, answers_with_error 3 / 7 / 9, error_by_2_of_4_with_author = 7 answers;
    # 5 of these 7 are among the author's 7 (9, 12, 20, 29, 35), the other two are 40 and 47
    ('материал и расположение. Первое предложение ответа',
     'материал и расположение. Из трёх других проверявших хотя бы двое отметили ошибку в 5 описаниях (по '
     'отдельности — в 3, 7 и 9), а вместе с первым хотя бы двое из четырёх — в 7 (5 из них отметил и первый). '
     'Первое предложение ответа'),
    # IV.F: fleiss_kappa_3_marks = 0.334; the author saw the hints and the removed sentences (review.html)
    ('Описания VLM проверил один из авторов без второго разметчика, а влияние',
     'Трое из четырёх проверявших описания VLM — авторы, первый проверял не вслепую, согласие остальных слабое '
     '(каппа Флейса 0,33), а влияние'),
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
