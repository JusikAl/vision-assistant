"""Where the time from confirmation to speech goes, from field logs.

Each `speech` record of a geo/test-mode log (JSONL) carries, since
2026-12-18, the split of confirmation-to-start written by
SafetyTtsService.speechTiming:

  wait_ms                until the speaker took the warning (an earlier
                         phrase, initialization, a native stop)
  handoff_ms             microphone release before speech (near 0 when the
                         wake listener is only muted)
  native_start_ms        speak request to the engine's start callback
  confirmed_to_start_ms  their total

Times are software callbacks, not recorded sound. Older records have none of
these fields and are counted as such.

    .venv\\Scripts\\python.exe tool/speech_timing_summary.py experiments/field/2026-12-20/*.jsonl
"""
import argparse
import glob
import json
import sys
from pathlib import Path

FIELDS = ("confirmed_to_start_ms", "wait_ms", "handoff_ms", "native_start_ms")


def percentile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * q
    low, high = int(position), min(int(position) + 1, len(ordered) - 1)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (position - low), 1)


def summarize(records):
    """records: speech dicts. Returns per field n/p50/p90/max and counts."""
    timed = [r for r in records if "confirmed_to_start_ms" in r]
    result = {"speech_records": len(records), "with_timing": len(timed), "fields": {}}
    for field in FIELDS:
        values = [float(r[field]) for r in timed if isinstance(r.get(field), (int, float))]
        result["fields"][field] = {
            "n": len(values),
            "p50": percentile(values, 0.5),
            "p90": percentile(values, 0.9),
            "max": round(max(values), 1) if values else None,
        }
    totals = [float(r["confirmed_to_start_ms"]) for r in timed]
    result["over_500_ms"] = sum(1 for v in totals if v > 500)
    # Which part dominated each slow start (> 500 ms).
    dominant = {}
    for r in timed:
        if float(r["confirmed_to_start_ms"]) <= 500:
            continue
        part = max(("wait_ms", "handoff_ms", "native_start_ms"), key=lambda f: float(r.get(f) or 0))
        dominant[part] = dominant.get(part, 0) + 1
    result["slow_dominated_by"] = dominant
    return result


def read(paths):
    records = []
    for path in paths:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("type") == "speech":
                    records.append(record)
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logs", nargs="+", help="JSONL logs (globs allowed)")
    args = parser.parse_args(argv)
    paths = [p for pattern in args.logs for p in (glob.glob(pattern) or [pattern]) if Path(p).is_file()]
    if not paths:
        print("no log files", file=sys.stderr)
        return 1
    print(json.dumps(summarize(read(paths)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
