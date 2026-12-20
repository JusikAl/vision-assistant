"""Detector speed in session logs (geo-*.jsonl), per engine where the log names it.

    python results/gpu_engine/session_speed.py geo-20261220-093000Z.jsonl ...

Prints per log: results per second over the whole run, the gap between results
(median, 90 %), the longest pause, and for each engine its frames, its model
time and the results per second while it was the one working. Logs before build
21 do not name the engine.
"""
import json
import statistics
import sys


def quantile(values, share):
    return sorted(values)[min(len(values) - 1, int(share * len(values)))]


for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    frames = [r for r in rows if r["type"] == "frame"]
    if len(frames) < 2:
        print(f"{path}: {len(frames)} frames")
        continue
    gaps = [b["mono_ms"] - a["mono_ms"] for a, b in zip(frames, frames[1:])]
    seconds = sum(gaps) / 1000
    print(f"{path}: {len(gaps) / seconds:.2f} results/s over {seconds:.0f} s; gap median {statistics.median(gaps):.0f} ms, "
          f"p90 {quantile(gaps, 0.9)} ms, longest {max(gaps)} ms")
    for engine in sorted({f.get("engine") or "not named" for f in frames}):
        own = [f for f in frames if (f.get("engine") or "not named") == engine]
        model = [f["model_ms"] for f in own if "model_ms" in f]
        # A gap belongs to the engine that worked during it.
        during = [gap for gap, f in zip(gaps, frames[1:]) if (f.get("engine") or "not named") == engine]
        print(f"  {engine}: {len(own)} frames, {1000 * len(during) / sum(during):.2f} results/s"
              + (f", model median {statistics.median(model):.0f} ms, p90 {quantile(model, 0.9):.0f} ms" if model else ""))
    for r in rows:
        if r["type"] == "session" and "engines" in r:
            print("  at start:", json.dumps(r["engines"], ensure_ascii=False))
        if r["type"] == "note" and r.get("event") in ("gpu_opened", "engine", "gpu_dropped"):
            print(f"  {r['mono_ms'] / 1000:.0f} s:", json.dumps({k: v for k, v in r.items() if k not in ("type", "t", "mono_ms")},
                                                             ensure_ascii=False))
