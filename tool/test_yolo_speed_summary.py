"""Unit tests for yolo_speed_summary.py on synthetic flutter logs (no phone)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yolo_speed_summary as summary  # noqa: E402

SHA = "8c2911fb" + "0" * 56


def write_run(directory, name, *, encoding="utf-8", engine="xnnpack-fp16", sha=SHA, complete=True,
              inference=(100.0, 120.0, 140.0), expected=SHA):
    config = {"engine": engine, "threads": 4, "requested_fp16": True, "requested_gpu": "",
              "requested_pin": True, "pinned_cores": [4, 5, 6, 7], "input_width": 256, "input_height": 416, "model_file": ""}
    lines = [
        f"I/flutter ( 123): OFFLINE YOLO CONFIG {json.dumps(config)}",
        f"I/flutter ( 123): OFFLINE YOLO MODEL {json.dumps({'bytes': 3000000, 'sha256': sha})}",
        f"I/flutter ( 123): CAMERA SAMPLES session=1 metric=inference_ms values={json.dumps(list(inference[:2]))}",
        f"I/flutter ( 123): CAMERA SAMPLES session=2 metric=inference_ms values={json.dumps(list(inference[2:]))}",
        "I/flutter ( 123): CAMERA SAMPLES session=1 metric=camera_to_result_ms values=[150.0,170.0]",
        'I/flutter ( 123): CAMERA STATS {"session":1,"n":2,"measurement_ms":1000,"native_packing_ms_avg":11.5}',
        'I/flutter ( 123): CAMERA STATS {"session":2,"n":1,"measurement_ms":1000}',
    ]
    if complete:
        lines.append("I/flutter ( 123): CAMERA SMOKE COMPLETE")
    (directory / f"{name}.log").write_text("\n".join(lines), encoding=encoding)
    (directory / f"{name}.tflite.log").write_text(
        "I/tflite  ( 123): Replacing 353 out of 355 node(s) with delegate (TfLiteXNNPackDelegate) node, "
        "yielding 5 partitions for subgraph 0.\n", encoding="utf-8")
    (directory / f"{name}.device.txt").write_text(
        f"config: {name}\nexpected_model_sha256: {expected}\nThermal Status: 1\ntemperature: 365\n", encoding="utf-8")


def test_parse_run_pools_sessions_and_reads_side_files(tmp_path):
    write_run(tmp_path, "pin_fp16")
    run = summary.parse_run(tmp_path / "pin_fp16.log")
    assert run["engine"] == "xnnpack-fp16"
    assert run["complete"] and run["sessions"] == 2
    assert run["inference_ms_n"] == 3 and run["inference_ms_p50"] == 120.0 and run["inference_ms_p95"] == 140.0
    assert run["camera_to_result_ms_p50"] in (150.0, 170.0)
    assert run["results"] == 3 and run["results_per_s"] == 1.5
    assert run["native_packing_ms"] == 11.5
    assert run["delegated_nodes"] == "353/355 TfLiteXNNPackDelegate"
    assert run["thermal_status_before"] == 1 and run["battery_c_before"] == 36.5
    assert not run.get("model_mismatch") and not run.get("fallback")
    assert "| 256x416 |" in summary.table([run])


def test_utf16_log_from_powershell_redirect(tmp_path):
    write_run(tmp_path, "base", encoding="utf-16")
    run = summary.parse_run(tmp_path / "base.log")
    assert run["inference_ms_p50"] == 120.0


def test_flags_wrong_model_fallback_and_incomplete_runs(tmp_path):
    write_run(tmp_path, "gpu16", engine="cpu-fallback-from-gpu-fp16", sha="1" * 64, complete=False)
    run = summary.parse_run(tmp_path / "gpu16.log")
    assert run["model_mismatch"] and run["fallback"] and not run["complete"]
    row = summary.table([run]).splitlines()[-1]
    assert "MODEL SHA DIFFERS" in row and "requested engine failed" in row and "incomplete" in row


def test_main_writes_json_and_markdown(tmp_path, monkeypatch, capsys):
    write_run(tmp_path, "base")
    write_run(tmp_path, "fp16")
    out = tmp_path / "out" / "summary"
    monkeypatch.setattr(sys, "argv", ["yolo_speed_summary.py", str(tmp_path), "--out", str(out)])
    summary.main()
    runs = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert [r["config"] for r in runs] == ["base", "fp16"]
    assert len(out.with_suffix(".md").read_text(encoding="utf-8").splitlines()) == 4  # header, rule, 2 runs
    assert "| base |" in capsys.readouterr().out
