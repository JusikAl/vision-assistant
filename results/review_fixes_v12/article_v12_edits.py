"""SIST2027_статья_RU_v12_6стр.docx from v11 (re-runnable; v11 is not changed).

    python results/review_fixes_v12/article_v12_edits.py <v11.docx> <v12.docx>

Fills the yellow voice places with the live trials of November 2026. Every number
comes from voice_live.json (voice_live.py); the script stops if they differ.
The green author fields stay. Reasons: edits.md.
"""
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'review_fixes_v3'))
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402

data = json.loads((HERE / 'voice_live.json').read_text(encoding='utf-8'))
v, w = data['vosk_button'], data['wake_word']['total']
sec = lambda ms: f'{ms / 1000:.2f}'.replace('.', ',')  # noqa: E731
describe = v['per_command']['Опиши окружение']
# The wording below (одно, две, ни одного) is written for exactly these counts
assert (v['commands'] - v['correct'], v['wrong_commands'], v['false_actions'], v['silence_false_actions']) == (2, 0, 1, 0)
woke = w['hits'] + w['misses']

EDITS = [
    ('Голосовая команда распознаётся в [X] % случаев, и описание начинает звучать через [Y] с.',
     f"При запуске кнопкой верно распознаны {v['correct']} из {v['commands']} голосовых команд одного говорящего."),
    ('Голосовое управление проверялось на [N] командах в помещении и на улице; верность распознавания отмечал автор, '
     'задержка считалась от конца команды до начала ответа.',
     f"Голосовое управление проверено на телефоне с одним говорящим, без испытаний на улице: {v['commands']} команд, "
     f"{v['other_phrases']} посторонних фраз и {v['silence']} проб тишины с запуском кнопкой и {w['trials']} проб "
     f"ключевого слова (прерванные не учитывались)."),
    ('Ключевое слово сработало в [..] из [N] попыток при [..] ложных срабатываниях за [..] мин записи; после этого '
     'команда распознана верно в [..] из [..] случаев ([X] %). Описание Qwen3-VL начинало звучать через [Y] с по медиане '
     '(p90 [..] с) после конца команды; сюда входят пауза, по которой Vosk определяет конец фразы, и служебная фраза о '
     'начале запроса.',
     f"При запуске кнопкой Vosk верно распознал {v['correct']} из {v['commands']} команд («опиши окружение» — "
     f"{describe['successes']} из {describe['attempts']}), ещё две отклонил. На {v['other_phrases']} посторонних фраз "
     f"пришлось одно ложное действие, на {v['silence']} проб тишины — ни одного. Результат готов через "
     f"{sec(v['after_last_word_ms']['median'])} с по медиане (p90 {sec(v['after_last_word_ms']['p90'])} с) после последнего "
     f"слова, включая паузу, по которой определяется конец фразы. Ключевое слово сработало в {w['hits']} из {woke} пробы, "
     f"но команда, сказанная сразу после него, распознана лишь в {w['commands_correct']} из {w['commands']} проб. Найденная "
     f"причина (конец ключевого слова попадал в текст команды) устранена, повторная проверка не проводилась."),
    ('а также задержка облачной модели не измерялись, голосовой интерфейс поддерживает только русский язык,',
     'а также задержка облачной модели и всего пути от голосовой команды до ответа не измерялись; голосовой интерфейс '
     'поддерживает только русский язык и проверен в ранней сборке, где команд было меньше,'),
    ('поддержку казахского языка и полевые испытания', 'проверку всего голосового пути с несколькими говорящими, поддержку '
                                                      'казахского языка и полевые испытания'),
    ('голосовой командой на русском языке и озвучивается через [Y] с.', 'голосовой командой на русском языке и озвучивается.'),
]


def main(src, dst):
    zin = zipfile.ZipFile(src)
    x = zin.read('word/document.xml').decode('utf-8')
    for old, new in EDITS:
        hits = [p for p in P_RE.findall(x) if old in para_text(p)]
        assert len(hits) == 1 and para_text(hits[0]).count(old) == 1, (len(hits), old[:80])
        x = x.replace(hits[0], replace_in_para(hits[0], old, new), 1)
    left = re.findall(r'\[(?:X|Y|N|\.\.)\]', ''.join(map(para_text, P_RE.findall(x))))
    assert not left, left
    x = x.replace('<w:highlight w:val="yellow"/>', '')
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, x.encode('utf-8') if item.filename == 'word/document.xml' else zin.read(item.filename))


if __name__ == '__main__':
    main(*sys.argv[1:])
