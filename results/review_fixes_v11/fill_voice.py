"""Puts the voice results of the field tests into the yellow places of article v11.

    python results/review_fixes_v11/fill_voice.py <v11.docx> <v12.docx> session_1.zip session_2.zip ...

Counts come from tool/voice_stats.py. Only calls by the wake word are taken (not
the on-screen button), and only «опиши окружение» answered by Qwen3-VL for the
latency. The yellow marking of the filled text is removed, the green author
fields stay. Nothing is written when a number is missing.
"""
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tool'), str(ROOT / 'results/review_fixes_v3')]
from article_v3_edits import P_RE, para_text, replace_in_para  # noqa: E402
from session_files import Session  # noqa: E402
from voice_stats import rows_of, statistics_of  # noqa: E402


def singular(n):
    return n % 10 == 1 and n % 100 != 11


def seconds(ms):
    return f'{ms / 1000:.1f}'.replace('.', ',')


def minutes(session):
    run = session.run
    if run.get('t_start_ms') is None or run.get('t_stop_ms') is None:
        raise SystemExit(f'{session.name}: нет времени начала или конца записи в session.json')
    return (run['t_stop_ms'] - run['t_start_ms']) / 60000


def numbers(paths):
    rows = [r for p in paths for r in rows_of(p)]
    voice = [r for r in rows if r['trigger'] != 'button']
    report = statistics_of(voice)
    describe = [r for r in voice if r['source'] == 'qwen' and r['matched_command'] == 'describeEnvironment']
    latency = statistics_of(describe)['latency']['qwen']
    wake, commands = report['wake'], report['commands']
    print(f"попыток {wake['n']}, сработало {wake['hits']}, ложных {report['false_activations']['total']}; "
          f"верно {commands['hits']} из {commands['n']}; описаний Qwen {latency['n']}")
    if len(rows) != len(voice):
        print(f'ВНИМАНИЕ: {len(rows) - len(voice)} команд по кнопке не учтены')
    if commands['unmarked']:
        print(f"ВНИМАНИЕ: {commands['unmarked']} команд без отметки «верно/неверно» не учтены в доле верных")
    if any(r['source'] == 'claude' for r in voice):
        print('ВНИМАНИЕ: есть ответы Claude, а в тексте сказано, что задержка облачной модели не измерялась')
    if not (wake['n'] and commands['n'] and latency['n']):
        raise SystemExit('Не хватает данных: статья не записана')
    return dict(n=wake['n'], hits=wake['hits'], false=report['false_activations']['total'],
                minutes=round(sum(minutes(Session(p)) for p in paths)), correct=commands['hits'], marked=commands['n'],
                percent=round(100 * commands['hits'] / commands['n']),
                median=seconds(latency['median_ms']), p90=seconds(latency['p90_ms']))


def pairs(v):
    false = ('без ложных срабатываний' if v['false'] == 0 else
             f"при {v['false']} ложн{'ом срабатывании' if singular(v['false']) else 'ых срабатываниях'}")
    return [
        ('распознаётся в [X] % случаев, и описание начинает звучать через [Y] с',
         f"распознаётся в {v['percent']} % случаев, и описание начинает звучать через {v['median']} с"),
        ('на [N] командах', f"на {v['n']} команд{'е' if singular(v['n']) else 'ах'}"),
        ('в [..] из [N] попыток при [..] ложных срабатываниях за [..] мин',
         f"в {v['hits']} из {v['n']} попыток {false} за {v['minutes']} мин"),
        ('в [..] из [..] случаев ([X] %)', f"в {v['correct']} из {v['marked']} случаев ({v['percent']} %)"),
        ('через [Y] с по медиане (p90 [..] с)', f"через {v['median']} с по медиане (p90 {v['p90']} с)"),
        ('озвучивается через [Y] с', f"озвучивается через {v['median']} с"),
    ]


def main(src, dst, *sessions):
    values = numbers([Path(s) for s in sessions])
    zin = zipfile.ZipFile(src)
    x = zin.read('word/document.xml').decode('utf-8')
    for old, new in pairs(values):
        hits = [p for p in P_RE.findall(x) if old in para_text(p)]
        assert len(hits) == 1 and para_text(hits[0]).count(old) == 1, (len(hits), old)
        x = x.replace(hits[0], replace_in_para(hits[0], old, new), 1)
        print('  ', new)
    left = re.findall(r'\[(?:X|Y|N|\.\.)\]', ''.join(map(para_text, P_RE.findall(x))))
    assert not left, left
    x = x.replace('<w:highlight w:val="yellow"/>', '')
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, x.encode('utf-8') if item.filename == 'word/document.xml' else zin.read(item.filename))


if __name__ == '__main__':
    main(*sys.argv[1:])
