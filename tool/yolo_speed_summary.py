"""Summarise the phone runs of tool/yolo_speed_matrix.ps1 into one table.

Each run directory entry is `<config>.log` (flutter run output of
tool/yolo_camera_smoke.dart) with optional `<config>.tflite.log` (logcat of
the TFLite runtime: delegated node counts) and `<config>.device.txt`
(thermal status and battery temperature before the run).

    python tool/yolo_speed_summary.py build/speed_matrix --out build/speed_matrix/summary

Only what the logs contain is reported; a run without CAMERA SAMPLES has no
speed row. Medians and p95 pool the samples of all sessions of a config;
`results_per_s` is delivered results over measured time, not 1000/invoke.
"""
import argparse
import json
import re
import statistics
from pathlib import Path

CONFIG_RE = re.compile(r"OFFLINE YOLO CONFIG (\{.*\})")
MODEL_RE = re.compile(r"OFFLINE YOLO MODEL (\{.*\})")
SAMPLES_RE = re.compile(r"CAMERA SAMPLES session=(\d+) metric=(\w+) values=(\[.*\])")
STATS_RE = re.compile(r"CAMERA STATS (\{.*\})")
DELEGATE_RE = re.compile(r"Replacing (\d+) out of (\d+) node\(s\) with delegate \((\w+)\)")
METRICS = ("inference_ms", "camera_to_result_ms", "frame_ms", "preprocess_ms")


def quantile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def read_log(path):
    """flutter output saved by PowerShell `>` is UTF-16; Start-Process writes UTF-8."""
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def parse_run(log_path):
    text = read_log(log_path)
    run = {"config": log_path.stem, "complete": "CAMERA SMOKE COMPLETE" in text,
           "error": None, "engine": None, "settings": None, "model": None}
    error = re.search(r"CAMERA SMOKE ERROR (.*)", text)
    if error:
        run["error"] = error.group(1).strip()
    configs = CONFIG_RE.findall(text)
    if configs:
        run["settings"] = json.loads(configs[-1])
        run["engine"] = run["settings"].get("engine")
    models = MODEL_RE.findall(text)
    if models:
        run["model"] = json.loads(models[-1])

    samples = {metric: [] for metric in METRICS}
    sessions = set()
    for session, metric, values in SAMPLES_RE.findall(text):
        if metric in samples:
            sessions.add(int(session))
            samples[metric].extend(v for v in json.loads(values) if v is not None)
    stats = [json.loads(s) for s in STATS_RE.findall(text)]
    results = sum(s.get("n", 0) for s in stats)
    seconds = sum(s.get("measurement_ms", 0) for s in stats) / 1000
    run["sessions"] = len(sessions)
    run["results"] = results
    run["results_per_s"] = round(results / seconds, 2) if seconds > 0 else None
    packing = [s["native_packing_ms_avg"] for s in stats if "native_packing_ms_avg" in s]
    run["native_packing_ms"] = round(statistics.median(packing), 2) if packing else None
    for metric, values in samples.items():
        if values:
            run[f"{metric}_p50"] = round(quantile(values, 0.5), 1)
            run[f"{metric}_p95"] = round(quantile(values, 0.95), 1)
            run[f"{metric}_n"] = len(values)

    tflite = log_path.with_name(log_path.stem + ".tflite.log")
    if tflite.exists():
        found = DELEGATE_RE.findall(read_log(tflite))
        if found:
            replaced, total, name = found[-1]
            run["delegated_nodes"] = f"{replaced}/{total} {name}"
    device = log_path.with_name(log_path.stem + ".device.txt")
    if device.exists():
        info = read_log(device)
        status = re.search(r"Thermal Status:\s*(\d+)", info)
        battery = re.search(r"temperature:\s*(\d+)", info)
        run["thermal_status_before"] = int(status.group(1)) if status else None
        run["battery_c_before"] = int(battery.group(1)) / 10 if battery else None
        expected = re.search(r"expected_model_sha256:\s*([0-9a-f]{64})", info)
        actual = (run.get("model") or {}).get("sha256")
        if expected and actual and expected.group(1) != actual:
            run["model_mismatch"] = True
    if run.get("engine", "") and run["engine"].startswith("cpu-fallback"):
        run["fallback"] = True
    return run


def input_size(settings):
    """Model input as WxH (older logs: the square side)."""
    if settings.get("input_width"):
        return f"{settings['input_width']}x{settings['input_height']}"
    return str(settings.get("side", ""))


def table(runs):
    head = ["config", "engine", "threads", "pinned", "input WxH", "model sha", "invoke p50/p95 ms",
            "camera->result p50/p95 ms", "results/s", "delegated", "thermal", "battery C", "note"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for run in runs:
        settings = run.get("settings") or {}
        model = run.get("model") or {}

        def pair(metric):
            p50 = run.get(f"{metric}_p50")
            return "" if p50 is None else f"{p50} / {run.get(f'{metric}_p95')}"

        notes = []
        if not run["complete"]:
            notes.append("incomplete")
        if run["error"]:
            notes.append("error: " + run["error"][:60])
        if run.get("model_mismatch"):
            notes.append("MODEL SHA DIFFERS FROM EXPECTED")
        if run.get("fallback"):
            notes.append("requested engine failed")
        note = "; ".join(notes)
        cells = [run["config"], run.get("engine") or "", str(settings.get("threads", "")),
                 ",".join(map(str, settings.get("pinned_cores", []))), input_size(settings),
                 (model.get("sha256") or "")[:8], pair("inference_ms"), pair("camera_to_result_ms"),
                 "" if run.get("results_per_s") is None else str(run["results_per_s"]),
                 run.get("delegated_nodes", ""),
                 "" if run.get("thermal_status_before") is None else str(run["thermal_status_before"]),
                 "" if run.get("battery_c_before") is None else str(run["battery_c_before"]), note]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", type=Path, help="directory with <config>.log files")
    parser.add_argument("--out", type=Path, help="write <out>.json and <out>.md")
    args = parser.parse_args()
    logs = sorted(p for p in args.runs.glob("*.log") if not p.name.endswith(".tflite.log"))
    if not logs:
        raise SystemExit(f"no <config>.log files in {args.runs}")
    runs = [parse_run(p) for p in logs]
    text = table(runs)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.with_suffix(".json").write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
        args.out.with_suffix(".md").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
