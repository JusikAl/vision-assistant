"""One answer set for the VLM filter evaluation, its decisions and its latency.

The article used two Qwen answer sets for the same 60 test images: the filter
study asked "Опиши сцену." (206 sentences, experiments/vlm_filter), the
grounding study asked the app's question with detector hints (config v2,
204 sentences, experiments/vlm_hallucination/test). This tool keeps one:

  build     normal half = the v2 answers (the app's question + hints, the
            backend's current prompt and sampling), provocative half = the 60
            provocative answers of experiments/vlm_filter (same images).
  decide    every sentence through the server filter (backend/
            vlm_answer_filter.py, rules of assets/config/vlm_filter_rules.json):
            the rule that drops it, and separately the grounding check with
            the detector evidence of the frame. CSV, one row per sentence.
  latency   the server's streaming path (vlm_service.SpokenAnswer.add, one
            call per finished sentence, with detector evidence) timed per
            sentence and per answer; median and p90 over the set.

    .venv\\Scripts\\python.exe tool/review/vlm_filter_set.py build
    .venv\\Scripts\\python.exe tool/review/vlm_filter_set.py decide
    .venv\\Scripts\\python.exe tool/review/vlm_filter_set.py latency
    .venv\\Scripts\\python.exe tool/vlm_filter_eval.py annotate \\
        --responses results/review_fixes/vlm_filter/responses.jsonl --out results/review_fixes/vlm_filter
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import vlm_answer_filter as answer_filter  # noqa: E402

OUT = ROOT / "results" / "review_fixes" / "vlm_filter"
FILTER_SET = ROOT / "experiments" / "vlm_filter" / "responses.jsonl"
V2_SET = ROOT / "experiments" / "vlm_hallucination" / "test" / "responses.jsonl"
TASK = "describe"


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]


def build(args) -> int:
    old = load(FILTER_SET)
    v2 = {r["image_index"]: r for r in load(V2_SET) if r["config"] == "v2"}
    provocative = [r for r in old if r["model"] == "qwen" and r["prompt_type"] == "provocative"]
    normal_images = {int(r["id"][:2]): r["image"] for r in old if r["prompt_type"] == "normal"}
    if sorted(v2) != sorted(normal_images) or any(v2[i]["image"] != normal_images[i] for i in v2):
        raise SystemExit("the v2 set and the filter set do not use the same 60 images")
    normal = []
    for index in sorted(v2):
        r = v2[index]
        normal.append({"id": f"{index:02d}-qwen-normal", "image": r["image"], "model": "qwen",
                       "prompt_type": "normal", "question": r["question"], "hints": r["hints"],
                       "evidence": r.get("evidence"), "raw": r["raw"], "served": r["served"],
                       "stop_reason": r["stop_reason"], "model_id": r["model_id"], "engine": r["engine"],
                       "image_tokens": r["image_tokens"], "presence_penalty": r["presence_penalty"],
                       "temperature": r["temperature"], "timings": r["timings"], "error": r["error"],
                       "latency_ms": r["latency_ms"], "t": r["t"], "source": f"{V2_SET.relative_to(ROOT)} {r['id']}"})
    rows = sorted(normal + [{**r, "source": f"{FILTER_SET.relative_to(ROOT)} {r['id']}"} for r in provocative],
                  key=lambda r: r["id"])
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "responses.jsonl").open("w", encoding="utf-8") as stream:
        for r in rows:
            stream.write(json.dumps(r, ensure_ascii=False) + "\n")
    count = {k: sum(len(answer_filter.sentences(r["served"] or "")) for r in rows if r["prompt_type"] == k)
             for k in ("normal", "provocative")}
    print(f"{len(rows)} answers, sentences {count} = {sum(count.values())} -> {args.out / 'responses.jsonl'}")
    return 0


def decide(args) -> int:
    rules = answer_filter.load_rules()
    rows = []
    for r in load(args.out / "responses.jsonl"):
        evidence = set(r["evidence"]) if r.get("evidence") is not None else None
        for k, sentence in enumerate(answer_filter.sentences(r.get("served") or ""), 1):
            rule = answer_filter.matching_rule(sentence, TASK, rules)
            unsupported = answer_filter.unsupported(sentence, evidence, TASK, rules) if evidence is not None else []
            rows.append({"item": f"{r['id']}#{k}", "prompt_type": r["prompt_type"], "rule": rule or "",
                         "dropped_by_rule": int(rule is not None),
                         "grounding_unsupported": ";".join(unsupported),
                         "dropped_by_grounding": int(rule is None and bool(unsupported)),
                         "sentence": sentence})
    with (args.out / "decisions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {}
    for kind in ("normal", "provocative", "all"):
        subset = [x for x in rows if kind == "all" or x["prompt_type"] == kind]
        by_rule = {}
        for x in subset:
            if x["rule"]:
                by_rule[x["rule"]] = by_rule.get(x["rule"], 0) + 1
        summary[kind] = {"sentences": len(subset), "dropped_by_rule": sum(x["dropped_by_rule"] for x in subset),
                         "dropped_by_grounding": sum(x["dropped_by_grounding"] for x in subset), "by_rule": by_rule}
    (args.out / "decisions_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                     encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def latency(args) -> int:
    from vlm_service import SpokenAnswer

    responses = [r for r in load(args.out / "responses.jsonl") if r.get("served")]
    per_sentence, per_answer = [], []
    for r in responses:
        evidence = set(r["evidence"]) if r.get("evidence") is not None else None
        parts = answer_filter.sentences(r["served"])
        sentence_runs = [[] for _ in parts]
        answer_runs = []
        for _ in range(args.repeat):
            answer = SpokenAnswer(TASK, 10_000, evidence=evidence)
            total = 0.0
            for k, sentence in enumerate(parts):
                started = time.perf_counter()
                answer.add(sentence)
                spent = (time.perf_counter() - started) * 1000
                sentence_runs[k].append(spent)
                total += spent
            answer_runs.append(total)
        per_sentence += [statistics.median(v) for v in sentence_runs]
        per_answer.append(statistics.median(answer_runs))
    report = {"path": "backend/vlm_service.py SpokenAnswer.add per finished sentence (server, streaming)",
              "repeat": args.repeat, "machine": "development laptop (the article's server)",
              "per_sentence_ms": {"n": len(per_sentence), "median": round(statistics.median(per_sentence), 4),
                                  "p90": round(p90(per_sentence), 4), "max": round(max(per_sentence), 4)},
              "per_answer_ms": {"n": len(per_answer), "median": round(statistics.median(per_answer), 4),
                                "p90": round(p90(per_answer), 4), "max": round(max(per_answer), 4)}}
    (args.out / "latency_server.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("build", "decide", "latency"))
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--repeat", type=int, default=50)
    args = parser.parse_args(argv)
    return {"build": build, "decide": decide, "latency": latency}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
