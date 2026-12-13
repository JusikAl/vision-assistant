"""tool/voice_stats.py on small tables."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import voice_stats as vs  # noqa: E402
from session_files import percentile, wilson  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ["id", "t_wake_ms", "t_cmd_end_ms", "recognized_text", "matched_command", "source", "t_request_sent_ms",
           "t_first_sentence_ms", "t_speech_start_ms", "t_speech_end_ms", "error", "said_text", "correct", "trigger",
           "false_wake", "t_final_ms", "t_ack_start_ms", "t_row_ms", "wall_ms", "wake_score"]


def row(**cells):
    return {**dict.fromkeys(COLUMNS), "source": "none", "trigger": "wake", "false_wake": "0", "t_wake_ms": "1000",
            **cells}


def answer(source, latency, **cells):
    return row(source=source, t_cmd_end_ms="2000", t_speech_start_ms=str(2000 + latency), correct="1",
               recognized_text="опиши окружение", matched_command="describeEnvironment", **cells)


def test_wake_rate_false_activations_and_accuracy():
    report = vs.statistics_of([
        answer("qwen", 3000),
        row(error="no_command"),                                    # fired by itself
        row(false_wake="1", recognized_text="стоп"),                # «Я не звал»
        row(error="no_command", correct="0", said_text="читай"),    # a real call, not understood
        row(trigger="button", t_wake_ms=None, recognized_text="стоп", correct="0"),
        row(trigger="missed", t_wake_ms=None, error="wake_missed"),
        row(trigger="missed", t_wake_ms=None, error="wake_missed_mic_busy"),
    ])
    assert (report["wake"]["hits"], report["wake"]["n"]) == (2, 4)
    assert report["wake"]["missed_while_microphone_busy"] == 1
    assert report["wake"]["without_those"]["n"] == 3
    assert report["false_activations"] == {"total": 2, "marked_by_tester": 1, "no_command": 1}
    assert (report["commands"]["hits"], report["commands"]["n"], report["commands"]["unmarked"]) == (1, 3, 0)


def test_latency_is_split_by_source_and_leaves_failed_answers_out():
    rows = [answer("qwen", v) for v in (1000, 2000, 3000, 4000, 9000)]
    rows += [answer("claude", 2500, t_request_sent_ms="4200"), answer("claude", 99999, error="answer_cut: reset")]
    report = vs.statistics_of(rows)["latency"]
    assert (report["qwen"]["n"], report["qwen"]["median_ms"], report["qwen"]["p90_ms"]) == (5, 3000, 9000)
    assert (report["claude"]["n"], report["claude"]["median_ms"]) == (1, 2500)
    assert report["claude"]["steps_median_ms"]["t_request_sent_ms"] == 2200
    assert "ocr" not in report


def test_reads_a_csv_file_and_prints(tmp_path, capsys):
    path = tmp_path / "voice_commands.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, COLUMNS)
        writer.writeheader()
        writer.writerow(answer("qwen", 3000))
    assert vs.main([str(path), "--out", str(tmp_path / "voice.json")]) == 0
    out = capsys.readouterr().out
    assert "qwen: от конца команды до начала ответа медиана 3000 мс" in out and "claude: ответов нет" in out


def test_reads_what_the_app_writes():
    # test/test_mode_test.dart: a right answer by Qwen, a wake word that fired by
    # itself, a wrong one by the button, two missed calls (one with the app busy).
    report = vs.statistics_of(vs.rows_of(ROOT / "test" / "fixtures" / "test_session"))
    assert (report["wake"]["hits"], report["wake"]["n"], report["wake"]["missed_while_microphone_busy"]) == (1, 3, 1)
    assert report["false_activations"]["marked_by_tester"] == 1
    assert (report["commands"]["hits"], report["commands"]["n"]) == (1, 2)
    assert (report["latency"]["qwen"]["n"], report["latency"]["qwen"]["median_ms"]) == (1, 607200 - 601300)


def test_empty_table_has_no_shares():
    report = vs.statistics_of([])
    assert report["wake"]["share"] is None and report["latency"]["qwen"]["n"] == 0
    vs.print_report(report)


def test_percentile_and_interval():
    assert percentile([], 0.9) is None and percentile([5], 0.9) == 5
    low, high = wilson(8, 10)
    assert round(low, 3) == 0.490 and round(high, 3) == 0.943
