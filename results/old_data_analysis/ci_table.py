"""95 % confidence intervals for the shares and medians reported in the article.

Shares: Wilson score interval. Every count is read from the file that produced
it (path in "source"). Median time to speech: percentile bootstrap over
tracks (10 000 resamples, seed 0); tracks of one walk are not independent, so
this interval is too narrow rather than too wide.

Run after size_slices.py and latency_breakdown.py:
    .venv\\Scripts\\python.exe results/old_data_analysis/ci_table.py --out results/old_data_analysis/ci_table.json
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def share(name, k, n, source):
    return {"name": name, "k": k, "n": n, "share": round(k / n, 4), "ci95": wilson(k, n), "source": source}


def bootstrap_median(values, resamples=10_000, seed=0):
    rng = random.Random(seed)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(resamples))
    return [round(medians[int(0.025 * resamples)], 3), round(medians[int(0.975 * resamples) - 1], 3)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    test = load("tool/quality/test_final.json")
    person = next(r for r in test["table4"] if r["class"] == "Person")
    sizes = load("results/old_data_analysis/size_slices.json")
    allc = sizes["all_warning_classes"]["all"]
    voice = load("results/review_fixes_v12/voice_live.json")["vosk_button"]
    describe = next(v for k, v in voice["per_command"].items() if v["successes"] < v["attempts"])
    author = load("experiments/vlm_hallucination/human50/summary.json")
    friends = load("experiments/vlm_hallucination/human50/friends_summary.json")
    filt = load("results/review_fixes/vlm_filter/decisions_summary.json")
    latency = load("results/old_data_analysis/latency_breakdown.json")["article_three_walks"]
    delays = [t["delay_s"] for log in latency["logs"] for t in log["tracks"]]

    rows = [
        share("person missed, threshold 0.15, cleaned test", person["fn"], person["gt"], "tool/quality/test_final.json"),
        share("21 warning classes missed, cleaned test", allc["missed"], allc["gt"], "results/old_data_analysis/size_slices.json"),
        share("person missed, box >= 1 % of image", sizes["person"]["medium_or_large"]["missed"],
              sizes["person"]["medium_or_large"]["gt"], "results/old_data_analysis/size_slices.json"),
        share("voice commands correct, push-to-talk", voice["correct"], voice["commands"], "results/review_fixes_v12/voice_live.json"),
        share("'describe the surroundings' correct", describe["successes"], describe["attempts"], "results/review_fixes_v12/voice_live.json"),
        share("false activations on unrelated phrases", voice["false_actions"], voice["other_phrases"], "results/review_fixes_v12/voice_live.json"),
        share("false activations on silence", voice["silence_false_actions"], voice["silence"], "results/review_fixes_v12/voice_live.json"),
        share("VLM descriptions with an error, 2 of 3 blind reviewers", friends["error_by_2_of_3"]["answers_with_error"], 50,
              "experiments/vlm_hallucination/human50/friends_summary.json"),
        share("VLM descriptions with an error, first (non-blind) reviewer", author["with_error"], author["answers"],
              "experiments/vlm_hallucination/human50/summary.json"),
        share("filter: rejected sentences, provocative answers", filt["provocative"]["dropped_by_rule"],
              filt["provocative"]["sentences"], "results/review_fixes/vlm_filter/decisions_summary.json"),
        share("filter: rejected sentences, descriptions", filt["normal"]["dropped_by_rule"], filt["normal"]["sentences"],
              "results/review_fixes/vlm_filter/decisions_summary.json"),
        share("objects with a warning, three walks", latency["spoken_tracks"], latency["alerted_tracks"],
              "results/old_data_analysis/latency_breakdown.json"),
    ]
    report = {
        "method": "Wilson score interval, z = 1.96; median: percentile bootstrap over tracks",
        "shares": rows,
        "median_time_to_speech_s": {"median": round(statistics.median(delays), 3), "n": len(delays),
                                    "ci95_bootstrap": bootstrap_median(delays),
                                    "source": "results/old_data_analysis/latency_breakdown.json"},
    }
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for r in rows:
        print(f"{r['name'][:60]:60} {r['k']:>4}/{r['n']:<5} {100 * r['share']:5.1f} %  "
              f"[{100 * r['ci95'][0]:.1f}; {100 * r['ci95'][1]:.1f}]")
    m = report["median_time_to_speech_s"]
    print(f"median time to speech {m['median']} s, n={m['n']}, 95 % CI {m['ci95_bootstrap']}")


if __name__ == "__main__":
    main()
