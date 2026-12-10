"""Every sentence the grounding check removes, for the decision to keep it.

The grounding check (backend/vlm_answer_filter.py, the same rules on the
phone) drops a sentence that names a reliably detected class the detector did
not find on the frame. Two answer sets of the current setup (config v2):

  test60    the 60 ROD test images of the filter and grounding studies
            (experiments/vlm_hallucination/test/responses.jsonl)
  review20  the 20 review images (experiments/vlm_hallucination/review20_current)

Column in_ground_truth says whether the dataset's own boxes for the image
contain the removed class (ROD labels, made by people; "truth" of the record).
Column ai_review holds the AI review's note where one exists (not a human
label); human_verdict is empty: write true (the sentence was right) or false.

    .venv\\Scripts\\python.exe tool/review/grounding_removals.py --out results/review_fixes/grounding_removals.csv
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import vlm_answer_filter as answer_filter  # noqa: E402

SETS = {"test60": ROOT / "experiments/vlm_hallucination/test/responses.jsonl",
        "review20": ROOT / "experiments/vlm_hallucination/review20_current/responses.jsonl"}
REVIEW = ROOT / "experiments/vlm_hallucination/review20_current/review.json"


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    rules = answer_filter.load_rules()
    notes = {r["image_id"]: "; ".join(f["note"] for f in r["findings"] if f["type"] == "grounding_removed_true")
             for r in json.loads(REVIEW.read_text(encoding="utf-8"))["reviews"]}
    rows = []
    for name, path in SETS.items():
        for r in load(path):
            if r.get("config") != "v2" or not r.get("served"):
                continue
            evidence = set(r.get("evidence") or [])
            for k, sentence in enumerate(answer_filter.sentences(r["served"]), 1):
                rule = answer_filter.matching_rule(sentence, "describe", rules, evidence)
                if not (rule and rule.startswith("grounding_")):
                    continue
                rows.append({"set": name, "image": r["image"],
                             "image_no": r["image_index"] + 1 if name == "review20" else r["image_index"],
                             "sentence_no": k, "sentence": sentence, "rule": rule,
                             "unsupported": ";".join(answer_filter.unsupported(sentence, evidence, "describe", rules)),
                             "in_ground_truth": ";".join(
                                 f"{c}={'yes' if c in set(r.get('truth') or []) else 'no'}"
                                 for c in answer_filter.unsupported(sentence, evidence, "describe", rules)),
                             "detector_evidence": ";".join(sorted(evidence)), "hints": ";".join(r.get("hints") or []),
                             "ai_review": notes.get(r["image_index"] + 1, "") if name == "review20" else "",
                             "human_verdict": ""})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for name in SETS:
        subset = [x for x in rows if x["set"] == name]
        by = {}
        for x in subset:
            for c in x["unsupported"].split(";"):
                by[c] = by.get(c, 0) + 1
        print(f"{name}: {len(subset)} sentences removed, by class {by}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
