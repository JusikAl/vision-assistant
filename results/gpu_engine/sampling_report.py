"""Compares whole frames with the detector's own pixels in one run of a
FRAME_SAMPLING=turns build (both by turns, every 8 s).

    python results/gpu_engine/sampling_report.py geo-....jsonl [...]

Split by the pause the heat policy asks for (limit_ms): at 41 C and more the
next frame is no longer prepared in advance, which is a different regime. The
first 10 s of a run and the first second after each switch are left out.
"""
import json
import statistics as st
import sys

for path in sys.argv[1:]:
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip().endswith("}")]
    frames = [r for r in rows if r["type"] == "frame"]
    # A picture for the recorder needs a whole frame also in a sampled turn:
    # a turn is sampled when most of its frames are.
    groups, start = {}, 0
    turn, last_switch = None, 0
    for a, b in zip(frames, frames[1:]):
        near = [f for f in frames if abs(f["mono_ms"] - b["mono_ms"]) <= 900]
        now = sum(bool(f.get("sampled")) for f in near) * 2 > len(near)
        if now != turn:
            turn, last_switch = now, b["mono_ms"]
        if b["mono_ms"] < 10000 or b["mono_ms"] - last_switch < 1000:
            continue
        groups.setdefault((b.get("limit_ms", 0), now), []).append(
            (b["mono_ms"] - a["mono_ms"], b["model_ms"], b["frame_age_ms"], bool(b.get("sampled"))))
    print(path)
    for (limit, sampled), values in sorted(groups.items()):
        gaps = [v[0] for v in values]
        print(f"  limit {limit:3} ms, {'own pixels ' if sampled else 'whole frame'}: {1000 * len(gaps) / sum(gaps):5.2f}/s over {sum(gaps) / 1000:4.0f} s, "
              f"gap median {st.median(gaps):3.0f}, model {st.median(v[1] for v in values):3.0f}, frame to result {st.median(v[2] for v in values):3.0f} ms, "
              f"outside the model {st.median(v[0] - v[1] for v in values):3.0f} ms, sampled {100 * sum(v[3] for v in values) // len(values)} %")
