import json

import speech_timing_summary as summary


def test_split_and_slow_parts(tmp_path):
    log = tmp_path / "walk.jsonl"
    rows = [
        {"type": "session"},
        {"type": "speech", "key": "old"},  # before 2026-12-18: no timing
        {"type": "speech", "confirmed_to_start_ms": 120.0, "wait_ms": 0.0,
         "handoff_ms": 80.0, "native_start_ms": 40.0},
        {"type": "speech", "confirmed_to_start_ms": 900.0, "wait_ms": 820.0,
         "handoff_ms": 0.0, "native_start_ms": 80.0},
        {"type": "speech", "confirmed_to_start_ms": 700.0, "wait_ms": 0.0,
         "handoff_ms": 10.0, "native_start_ms": 690.0},
        {"type": "frame"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    result = summary.summarize(summary.read([log]))
    assert result["speech_records"] == 4
    assert result["with_timing"] == 3
    assert result["fields"]["confirmed_to_start_ms"]["p50"] == 700.0
    assert result["fields"]["handoff_ms"]["max"] == 80.0
    assert result["over_500_ms"] == 2
    assert result["slow_dominated_by"] == {"wait_ms": 1, "native_start_ms": 1}


def test_main_reports_missing_files(tmp_path, capsys):
    assert summary.main([str(tmp_path / "none.jsonl")]) == 1
