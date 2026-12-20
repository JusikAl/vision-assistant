"""Compares the settings of one YOLO_SWEEP run (lib/services/yolo_sweep_service.dart).

    python results/gpu_engine/sweep_report.py <geo-*.jsonl>

The first three frames after every change of setting are left out.
"""
import json
import statistics as st
import sys

SKIP = 3


def quantile(values, share):
    return sorted(values)[min(len(values) - 1, int(share * len(values)))]


with open(sys.argv[1], encoding="utf-8") as file:
    lines = file.read().split("\n")
frames = []
for line in lines:
    try:
        row = json.loads(line)
    except ValueError:  # empty, or the line being written
        continue
    if row["type"] == "frame":
        frames.append(row)
turns, last = [], None
for row in frames:
    if row.get("engine") != last:
        turns.append([])
        last = row.get("engine")
    turns[-1].append(row)
settings = {}
for turn in turns:
    kept = turn[SKIP:]
    if len(kept) > 3:
        settings.setdefault(turn[0].get("engine"), []).append(kept)
print(f"{len(frames)} frames, {(frames[-1]['mono_ms'] - frames[0]['mono_ms']) / 1000:.0f} s")
print(f"{'setting':14}{'turns':>6}{'frames':>7}{'per s':>7}{'model':>7}{'p90':>6}{'age':>6}  model median of each turn")
for name, own in settings.items():
    rows = [r for turn in own for r in turn]
    gaps = [b["mono_ms"] - a["mono_ms"] for turn in own for a, b in zip(turn, turn[1:])]
    model = [r["model_ms"] for r in rows]
    age = [r["frame_age_ms"] for r in rows if r.get("frame_age_ms") is not None]
    print(f"{name:14}{len(own):6}{len(rows):7}{1000 * len(gaps) / sum(gaps):7.2f}{st.median(model):7.0f}{quantile(model, 0.9):6.0f}"
          f"{st.median(age) if age else 0:6.0f}  {[round(st.median(r['model_ms'] for r in turn)) for turn in own]}")
