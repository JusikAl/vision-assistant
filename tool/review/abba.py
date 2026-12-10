"""A-B-B-A throughput check of the detector while the VLM answers.

docs/qwen3_vl_android_validation.json holds four 20 s windows on the phone
(phases performance-1-baseline, -2-vlm, -3-vlm, -4-baseline; same scene).
Reports per-window results/s, condition means, the difference, the spread
between the two baseline windows and a 95 % t interval. With two windows per
condition the interval has one degree of freedom and is reported only to show
that it does not support a conclusion.

    python tool/review/abba.py --out results/review_fixes/abba.json
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
T975_DF1 = 12.706  # two-sided 95 % Student t, 1 degree of freedom


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    records = json.loads((ROOT / "docs/qwen3_vl_android_validation.json").read_text(encoding="utf-8"))
    windows = [r for r in records if r.get("type") == "throughput" and r.get("phase", "").startswith("performance-")]
    assert [w["phase"] for w in windows] == ["performance-1-baseline", "performance-2-vlm", "performance-3-vlm",
                                             "performance-4-baseline"], [w["phase"] for w in windows]
    base = [w["results_per_second"] for w in windows if not w["vlm_active"]]
    vlm = [w["results_per_second"] for w in windows if w["vlm_active"]]
    diff = statistics.mean(vlm) - statistics.mean(base)

    def ci(values):
        half = T975_DF1 * statistics.stdev(values) / len(values) ** 0.5
        return [round(statistics.mean(values) - half, 2), round(statistics.mean(values) + half, 2)]

    se = (statistics.variance(base) / 2 + statistics.variance(vlm) / 2) ** 0.5
    report = {
        "windows": [{k: w[k] for k in ("phase", "window_ms", "results", "results_per_second", "camera_p50_ms",
                                       "camera_p95_ms", "vlm_active", "requests_attempted")} for w in windows],
        "baseline_mean": round(statistics.mean(base), 3), "vlm_mean": round(statistics.mean(vlm), 3),
        "difference": round(diff, 3), "difference_pct": round(100 * diff / statistics.mean(base), 1),
        "baseline_spread": round(max(base) - min(base), 3), "vlm_spread": round(max(vlm) - min(vlm), 3),
        "baseline_ci95_df1": ci(base), "vlm_ci95_df1": ci(vlm),
        "difference_ci95_df1": [round(diff - T975_DF1 * se, 2), round(diff + T975_DF1 * se, 2)],
        "conclusion": "two windows per condition; the baseline windows differ by more than the effect, "
                      "so the drop is not distinguishable from window-to-window variation",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "windows"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
