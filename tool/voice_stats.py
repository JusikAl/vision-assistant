"""Voice command statistics from voice_commands.csv of the app's test mode.

    python tool/voice_stats.py session_2026-12-14_10-15-00.zip session_... [--out voice.json]

Arguments are session folders, exported zips or voice_commands.csv files.

  wake word hit rate     wakes that were meant / (those + «Сказал, не сработало»)
  false activations      the wake word fired and no command followed
                         (error no_command, and the tester did not say it was a
                         real call), or «Я не звал»
  command accuracy       «Распознано верно» / all marked commands
  latency                t_cmd_end_ms (end of the phrase by Vosk) to
                         t_speech_start_ms (the engine starts to speak the
                         answer), separately for claude and qwen; only answers
                         without an error

The latency contains Vosk's 0.9 s of silence that ends a phrase and the short
«Смотрю, подождите», which the app says to the end before it sends the request;
"steps" shows how much each part takes.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from session_files import Session, number, percentile, share, share_text  # noqa: E402

STEPS = [("t_final_ms", "распознавание завершено"), ("t_ack_start_ms", "начало «Смотрю, подождите»"),
         ("t_request_sent_ms", "запрос отправлен"), ("t_first_sentence_ms", "первое предложение получено"),
         ("t_speech_start_ms", "начало ответа"), ("t_speech_end_ms", "конец ответа")]


def rows_of(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return [{k: (v if v != "" else None) for k, v in row.items()} for row in csv.DictReader(stream)]
    return Session(path).rows("voice_commands.csv")


def is_false(row: dict) -> bool:
    if row["trigger"] != "wake":
        return False
    if row["false_wake"] == "1":
        return True
    # Marked by the tester, or with said text: it was a real call.
    return row["error"] == "no_command" and row["correct"] is None and row["said_text"] is None


def spread(values: list[float]) -> dict:
    return {"n": len(values), "median_ms": round(statistics.median(values)) if values else None,
            "p90_ms": round(percentile(values, 0.9)) if values else None,
            "min_ms": round(min(values)) if values else None, "max_ms": round(max(values)) if values else None}


def since_end(rows: list[dict], column: str) -> list[float]:
    return [number(r[column]) - number(r["t_cmd_end_ms"]) for r in rows
            if r[column] is not None and r["t_cmd_end_ms"] is not None]


def statistics_of(rows: list[dict]) -> dict:
    wakes = [r for r in rows if r["trigger"] == "wake"]
    false = [r for r in wakes if is_false(r)]
    missed = [r for r in rows if r["trigger"] == "missed"]
    busy = [r for r in missed if r["error"] == "wake_missed_mic_busy"]
    real = len(wakes) - len(false)
    commands = [r for r in rows if r["trigger"] != "missed" and not is_false(r)]
    marked = [r for r in commands if r["correct"] is not None]
    report = {
        "rows": len(rows),
        "wake": {**share(real, real + len(missed)),
                 "missed_while_microphone_busy": len(busy),
                 "without_those": share(real, real + len(missed) - len(busy))},
        "false_activations": {"total": len(false), "marked_by_tester": sum(r["false_wake"] == "1" for r in false),
                              "no_command": sum(r["false_wake"] != "1" for r in false)},
        "commands": {**share(sum(r["correct"] == "1" for r in marked), len(marked)),
                     "unmarked": len(commands) - len(marked)},
        "latency": {}, "errors": {}}
    for r in commands:
        if r["error"] is not None:
            key = r["error"].split(":")[0]
            report["errors"][key] = report["errors"].get(key, 0) + 1
    for source in ("claude", "qwen", "ocr"):
        answers = [r for r in commands if r["source"] == source and r["error"] is None
                   and r["t_cmd_end_ms"] is not None and r["t_speech_start_ms"] is not None]
        if source != "ocr" or answers:
            report["latency"][source] = {
                **spread(since_end(answers, "t_speech_start_ms")),
                "steps_median_ms": {column: spread(since_end(answers, column))["median_ms"] for column, _ in STEPS}}
    return report


def print_report(report: dict):
    wake, false, commands = report["wake"], report["false_activations"], report["commands"]
    print(f"Строк: {report['rows']}")
    print(f"Ключевое слово сработало: {share_text(wake)}")
    if wake["missed_while_microphone_busy"]:
        print(f"  из пропусков {wake['missed_while_microphone_busy']} пришлись на время, когда приложение говорило; "
              f"без них {share_text(wake['without_those'])}")
    print(f"Ложные срабатывания: {false['total']} (отмечено «Я не звал» {false['marked_by_tester']}, "
          f"сработало без команды {false['no_command']})")
    print(f"Команда распознана верно: {share_text(commands)}; без отметки {commands['unmarked']}")
    for source, data in report["latency"].items():
        if not data["n"]:
            print(f"{source}: ответов нет")
            continue
        print(f"{source}: от конца команды до начала ответа медиана {data['median_ms']} мс, "
              f"p90 {data['p90_ms']} мс, n = {data['n']}")
        for column, title in STEPS:
            if data["steps_median_ms"][column] is not None:
                print(f"    {data['steps_median_ms'][column]:6} мс  {title}")
    if report["errors"]:
        print("Ошибки:", ", ".join(f"{k} {v}" for k, v in sorted(report["errors"].items())))


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sessions", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, help="also write the numbers as JSON")
    args = parser.parse_args(argv)
    report = statistics_of([row for path in args.sessions for row in rows_of(path)])
    print_report(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
