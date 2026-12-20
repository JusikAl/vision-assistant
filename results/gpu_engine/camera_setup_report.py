"""Compares the camera setups of a CAMERA_SETUP=full,no-photo,small,no-preview build.

    python results/gpu_engine/camera_setup_report.py <folder>

<folder> holds the session logs (geo-*.jsonl) of the runs and cpu_<n>.txt of
camera_setup_run.sh, in the same order. The first 5 s of a run are left out.
"""
import json
import re
import statistics as st
import sys
from pathlib import Path

folder = Path(sys.argv[1])
logs = sorted(folder.glob("geo-*.jsonl"))
table = {}
for i, log in enumerate(logs):
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").split("\n") if line.endswith("}")]
    camera = rows[0].get("camera") or {}
    frames = [r for r in rows if r["type"] == "frame" and r["mono_ms"] >= 5000]
    if len(frames) < 10:
        print(f"{log.name}: only {len(frames)} frames, left out")
        continue
    gaps = [b["mono_ms"] - a["mono_ms"] for a, b in zip(frames, frames[1:])]
    run = {"per_s": 1000 * len(gaps) / sum(gaps), "model": st.median(r["model_ms"] for r in frames),
           "age": st.median(r["frame_age_ms"] for r in frames), "preview": camera.get("preview")}
    cpu = folder / f"cpu_{i}.txt"
    if cpu.exists():
        text = cpu.read_text(encoding="utf-8", errors="replace")
        cores = [int(v) for v in re.findall(r"core\d (\d+)%", text.split("-- threads")[0])]
        run["fast"] = sum(cores[4:]) / 4
        # "  12% (user 8, sys 4) core 7  name  process [pid]"
        use = [(int(m[1]), m[2]) for m in re.finditer(r"^\s*(\d+)% \(.*?\) core -?\d+\s+(.*)$", text, re.M)]
        run["camera"] = sum(v for v, who in use if "camera.provider" in who or "cameraserver" in who)
        run["screen"] = sum(v for v, who in use if "surfaceflinger" in who or "composer" in who or "1.raster" in who)
    table.setdefault(camera.get("setup"), []).append(run)
print(f"{'setup':12}{'preview':>12}{'runs':>5}{'per s':>7}{'model':>7}{'age':>6}{'fast cores':>11}{'camera':>8}{'screen':>8}  per s of each run")
for name, runs in table.items():
    def mid(key):
        values = [r[key] for r in runs if key in r]
        return st.median(values) if values else float("nan")
    print(f"{name or '?':12}{str(runs[0]['preview']):>12}{len(runs):5}{mid('per_s'):7.2f}{mid('model'):7.0f}{mid('age'):6.0f}"
          f"{mid('fast'):10.0f}%{mid('camera'):7.0f}%{mid('screen'):7.0f}%  {[round(r['per_s'], 1) for r in runs]}")
