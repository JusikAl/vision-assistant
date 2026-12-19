"""v14 from v13: the author's wording and light table styling (v13 is not changed).

    python results/review_fixes_v14/article_v14_edits.py <v13.docx> <v14.docx>
"""
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'review_fixes_v3'))
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402

HEAD = 'E7EDF4'  # light enough to print in grey

EDITS = [
    # development history is not reported in the article (the author's rule)
    (' После описанных тестов приложение дорабатывалось, повторные тесты не выполнялись.', ''),
    # the author's own wording, 2026-12-14
    ('YOLO11n и YOLO26n [37] обучены на одной выборке',
     'Экспериментальные исследования проводились на исследовательской версии программного прототипа. Оценка была '
     'направлена на определение эффективности алгоритмов обнаружения препятствий, формирования предупреждений и '
     'ограничения потенциально опасных ответов VLM. YOLO11n и YOLO26n [37] обучены на одной выборке'),
    ('Дальнейшая работа включает подбор радиуса зоны и оценку геоконтекстной адаптации на размеченных записях, '
     'экспертную разметку ответов моделей, проверку всего голосового пути с несколькими говорящими, поддержку '
     'казахского языка и полевые испытания с незрячими участниками.',
     'Дальнейшие исследования направлены на совершенствование геоконтекстной адаптации, расширение экспериментальной '
     'выборки и оценку эффективности системы в различных условиях эксплуатации.'),
    # citations [15], [18]-[21] of the old novelty items move to the paragraph on VLM errors
    ('Если модель произносит «путь свободен», ошибка становится угрозой безопасности.',
     'Если модель произносит «путь свободен», ошибка становится угрозой безопасности. В системах [15], [18], [19] ответ '
     'VLM напрямую формирует подсказку, поэтому ошибка модели попадает к пользователю. Известен принцип '
     'simplex-архитектуры, при котором безопасность обеспечивает простой проверенный контур, а сложный компонент лишь '
     'улучшает работу [20]. Геоданные в аналогах используются только для маршрута [21].'),
    # repeats and one-word last lines, cut to keep a reserve before page 7 (edits.md)
    ('; к этому добавляется время ответа VLM.', '.'),
    (' Расстояния не озвучиваются: монокулярная глубина на телефоне неточна.', ''),
    (' (при запуске кнопкой распознаны 38 из 40 команд)', ''),
    ('Поэтому расстояния используются только для ранжирования.', 'Поэтому расстояния служат только для ранжирования.'),
    ('Итак, фильтр перехватывает', 'Фильтр перехватывает'),
]

# Scientific novelty, the author's wording (2026-12-14): whole paragraphs by their start
NOVELTY = [
    ('1) Применение принципа simplex-архитектуры',
     '1) Предложена гибридная архитектура мобильной системы поддержки навигации незрячих и слабовидящих людей, основанная '
     'на функциональном разделении оперативного обнаружения препятствий и семантического описания окружающей среды с '
     'использованием визуально-языковых моделей.'),
    ('2) Механизм геоконтекстно-адаптивного формирования',
     '2) Разработан метод формирования предупреждений на основе классовых порогов уверенности, оптимизируемых по F2-мере, '
     'временного подтверждения объектов и геоконтекстной адаптации; экспериментально установлены преимущества и '
     'ограничения отдельных механизмов адаптации.'),
    ('3) Метод ограничения ответов VLM',
     '3) Предложен механизм ограничения потенциально опасных инструкций визуально-языковых моделей на основе программной '
     'фильтрации и сопоставления семантических описаний с результатами детекции объектов.'),
]


def shade_headers(x):
    """A light fill under the header row of every data table."""
    def tbl(m):
        if 'w:val="tablecolhead"' not in m.group():
            return m.group()
        end = m.group().index('</w:tr>')
        top = re.sub(r'(<w:tcW [^>]*/>)(?!<w:shd)', rf'\1<w:shd w:val="clear" w:color="auto" w:fill="{HEAD}"/>', m.group()[:end])
        return top + m.group()[end:]
    return re.sub(r'<w:tbl>.*?</w:tbl>', tbl, x, flags=re.S)


def main(src, dst):
    zin = zipfile.ZipFile(src)
    x = zin.read('word/document.xml').decode('utf-8')
    for old, new in EDITS:
        hits = [p for p in P_RE.findall(x) if old in para_text(p)]
        assert len(hits) == 1 and para_text(hits[0]).count(old) == 1, (len(hits), old)
        x = x.replace(hits[0], replace_in_para(hits[0], old, new), 1)
    for start, new in NOVELTY:
        hits = [p for p in P_RE.findall(x) if para_text(p).startswith(start)]
        assert len(hits) == 1, (len(hits), start)
        x = x.replace(hits[0], replace_in_para(hits[0], para_text(hits[0]), new), 1)
    x = shade_headers(x)
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, x.encode('utf-8') if item.filename == 'word/document.xml' else zin.read(item.filename))


if __name__ == '__main__':
    main(*sys.argv[1:])
