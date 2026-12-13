"""Voice numbers of article v12 from the live trials of 20 and 23 November 2026 (phone CPH2727, one speaker).

    python results/review_fixes_v12/voice_live.py --out results/review_fixes_v12/voice_live.json

Vosk, started with the button: docs/vosk_recognition_fix_trials.json (80 trials, one series, release build).
Wake word and command after it: every docs/tz11_*.json report (builds 2, 4, 5, 8). The openWakeWord model and
its threshold 0.88 are the same in all of them. A trial cut off by a warning or by navigation is left out: from
the wake word count when it was cut before the wake word, from the command count when it was cut after it.
Synthetic speech (oww_synthetic_checks, vosk_bench, wake_bench) is not used.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tool')]
from session_files import percentile, wilson  # noqa: E402
from vosk_recognition_fix_summary import summarize  # noqa: E402

WAKE = {2: 'tz11_initial_voice_report', 4: 'tz11_live_voice_code4', 5: 'tz11_live_voice_code5', 8: 'tz11_bare_wake_code8'}


def load(name):
    return json.loads((ROOT / 'docs' / f'{name}.json').read_text(encoding='utf-8-sig'))


def vosk():
    rows = load('vosk_recognition_fix_trials')
    s = summarize(rows)
    assert s['complete_series'] and not s['invalid_trials']
    latency = [r['measurement']['after_speech_ms'] for r in rows if r['kind'] == 'command']
    return {'commands': 40, 'correct': s['command_successes'], 'ci95': wilson(s['command_successes'], 40),
            'per_command': s['command_counts'],
            'wrong_commands': sum(r['kind'] == 'command' and not r['success'] and r['action']['command'] != 'unknown' for r in rows),
            'other_phrases': s['negative_attempts'], 'false_actions': s['negative_false_actions'],
            'silence': s['silence_attempts'], 'silence_false_actions': s['silence_false_actions'],
            'after_last_word_ms': {'n': len(latency), 'median': round(statistics.median(latency)), 'p90': round(percentile(latency, .9))}}


def wake():
    total = {'trials': 0, 'interrupted': 0, 'hits': 0, 'misses': 0, 'commands': 0, 'commands_correct': 0}
    builds = {}
    for build, name in WAKE.items():
        report = load(name)
        assert report['app']['version_code'] == build and report['app']['oww_threshold'] == .88
        t = report['voice_trials']
        command = [x for x in t if x['vosk_result'] in ('correct', 'incorrect_or_missing')]
        assert all(x['activated'] and x['expected_command'] != 'unknown' and not x.get('interrupted_by') for x in command)
        builds[build] = {'trials': len(t), 'interrupted': sum(x['oww_result'] == 'interrupted' for x in t),
                         'hits': sum(x['oww_result'] == 'hit' for x in t), 'misses': sum(x['oww_result'] == 'miss' for x in t),
                         'commands': len(command), 'commands_correct': sum(x['vosk_result'] == 'correct' for x in command)}
        for k in total:
            total[k] += builds[build][k]
    assert total['trials'] == total['interrupted'] + total['hits'] + total['misses']
    return {'total': total, 'ci95_wake': wilson(total['hits'], total['hits'] + total['misses']),
            'ci95_command': wilson(total['commands_correct'], total['commands']), 'builds': builds}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    report = {'vosk_button': vosk(), 'wake_word': wake()}
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    parser.parse_args().out.write_text(text, encoding='utf-8')
    print(text)
