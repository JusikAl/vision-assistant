"""SIST2027_статья_RU_v11_6стр.docx from SIST2027_статья_RU_v10.docx (re-runnable; v10 is not changed).

    python results/review_fixes_v11/article_v11_edits.py <v10.docx> <v11.docx>

v10 is the user's rewrite of v9 with yellow placeholders for the voice tests of
2026-12-14. No number is filled in here. Reasons for every edit: edits.md.

1. References: openWakeWord and Vosk are now cited before Claude and Qwen3-VL,
   so [29], [30], [27], [28] become [27]-[30]; the list is moved too.
2. Text edits: every (old, new) pair below.
3. The voice results get a paragraph of their own in IV.E, still yellow.
4. No hyphenation in the title and the author block.
"""
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'review_fixes_v3'))
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402

RENUMBER = {29: 27, 30: 28, 27: 29, 28: 30}

EDITS = [
    # Measured from the first frame above the threshold, not from the moment the object came into view
    ('а от появления объекта в кадре до начала предупреждения по медиане проходит 1,2 с.',
     'а в полевых записях от первого обнаружения объекта до начала предупреждения по медиане проходит 1,2 с.'),
    ('визуально-языковые модели; геоконтекст;', 'визуально-языковые модели; голосовое управление; геоконтекст;'),
    # "Shown to give no gain" is more than two unlabelled walks can show; field_zones.json: 0 of 81
    ('показано, что при порогах по F2-мере такая адаптация не даёт выигрыша.',
     'на двух прогулках снижение порога, уже низкого после подбора по F2-мере, не ускорило ни одного предупреждения.'),
    # SafetyService: 2 hits, at most one missed result between them, at least 120 ms apart
    ('после двух наблюдений в течение не менее 120 мс', 'после двух наблюдений в трёх последовательных кадрах с интервалом '
                                                         'не менее 120 мс'),
    (' в двух кадрах подряд.', ' в двух из трёх последовательных кадров.'),
    ('Голосовое управление проверялось на [N] командах в помещении и на улице.',
     'Голосовое управление проверялось на [N] командах в помещении и на улице; верность распознавания отмечал автор, '
     'задержка считалась от конца команды до начала ответа.'),
    ('Причины: пороги автомобилей', 'Вероятные причины: пороги автомобилей'),
    ('Работа на смартфоне, глубина и ответы VLM', 'Работа на смартфоне, глубина, VLM и голос'),
    # «слепых проверяющих» reads as blind people here
    ('По большинству голосов трёх слепых проверяющих ошибки', 'По большинству голосов трёх человек, проверявших вслепую, ошибки'),
    ('Первый проверяющий нашёл 7 описаний', 'Автор, проверявший первым, нашёл 7 описаний'),
    ('Точность OCR, геометрической оценки расстояния и навигации не измерялась,',
     'Точность OCR, геометрической оценки расстояния и навигации, а также задержка облачной модели не измерялись,'),
    ('выигрыша не дала; нужны меньший радиус зоны и размеченные записи.',
     'выигрыша не дала; далее предстоит проверить меньший радиус зоны на размеченных записях.'),
    # Shorter wording only: each saves one line on p. 4, so that Table IV stays there
    ('после просмотра ответов теста, поэтому его оценка оптимистична.', 'после просмотра ответов теста (оценка оптимистична).'),
    ('а дорожные знаки (0,49) и люди (0,70) пропускаются заметно чаще (протокол Ultralytics).',
     'а дорожные знаки (0,49) и люди (0,70) — заметно хуже (протокол Ultralytics).'),
    ('выборке общая доля пропусков составила', 'выборке доля пропусков составила'),
    ('Там же mAP50 составил 0,855, mAP50-95 — 0,687', 'Там же mAP50 — 0,855, mAP50-95 — 0,687'),
]

VOICE_OLD = ('Ключевое слово сработало в [..] из [N] команд, команда распознана верно в [X] %, а описание начинало звучать '
             'через [Y] с по медиане после конца команды (облачная модель — [..] с, Qwen3-VL — [..] с).')
# The app ends a phrase after 0.9 s of silence (Vosk endpointer) and says the notice to the end before the request.
VOICE_NEW = ('Ключевое слово сработало в [..] из [N] попыток при [..] ложных срабатываниях за [..] мин записи; после этого '
             'команда распознана верно в [..] из [..] случаев ([X] %). Описание Qwen3-VL начинало звучать через [Y] с по медиане (p90 [..] с) после конца команды; сюда входят '
             'пауза, по которой Vosk определяет конец фразы, и служебная фраза о начале запроса.')


def one(paras, test, what):
    hits = [p for p in paras if test(p)]
    assert len(hits) == 1, (len(hits), what)
    return hits[0]


def main(src, dst):
    zin = zipfile.ZipFile(src)
    x = zin.read('word/document.xml').decode('utf-8')

    # 1. citations in the text, then the list
    refs = [p for p in P_RE.findall(x) if 'w:val="references"' in p]
    assert len(refs) == 38, len(refs)
    body_end = x.index(refs[0])
    body = re.sub(r'\[(2[7-9]|30)\]', lambda m: f'[{RENUMBER[int(m.group(1))]}]', x[:body_end])
    tail = x[body_end:]
    block = tail[tail.index(refs[26]):tail.index(refs[29]) + len(refs[29])]
    assert block == ''.join(refs[26:30])
    tail = tail.replace(block, ''.join([refs[28], refs[29], refs[26], refs[27]]), 1)
    x = body + tail

    # 2. text
    for old, new in EDITS:
        p = one(P_RE.findall(x), lambda p: old in para_text(p), old[:80])
        assert para_text(p).count(old) == 1, old[:80]
        x = x.replace(p, replace_in_para(p, old, new), 1)

    # 3. voice paragraph
    p = one(P_RE.findall(x), lambda p: VOICE_OLD in para_text(p), 'voice')
    run = one(re.findall(r'<w:r>(?:(?!</w:r>).)*</w:r>', p, re.S), lambda r: VOICE_OLD in para_text(r), 'voice run')
    rest = p.replace(run, '', 1).replace('<w:t xml:space="preserve"> С presence penalty', '<w:t xml:space="preserve">С presence penalty', 1)
    assert 'с. С presence' in para_text(rest), para_text(rest)[-900:-600]
    head = re.match(r'<w:p[^>]*>(<w:pPr>.*?</w:pPr>)', p, re.S).group(1)
    voice = f'<w:p>{head}{run.replace(escape(VOICE_OLD), escape(VOICE_NEW))}</w:p>'
    assert para_text(voice) == VOICE_NEW
    x = x.replace(p, rest + voice, 1)

    # 4. title and authors
    for style in ('papertitle', 'Author'):
        x, n = re.subn(rf'<w:pStyle w:val="{style}"/>(?!<w:suppress)', rf'<w:pStyle w:val="{style}"/><w:suppressAutoHyphens/>', x)
        assert n >= 1, style

    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = x.encode('utf-8') if item.filename == 'word/document.xml' else zin.read(item.filename)
            zout.writestr(item, data)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
