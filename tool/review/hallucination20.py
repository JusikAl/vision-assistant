"""Human annotation of the 20 Qwen3-VL descriptions (current setup, config v2).

The article's "6 of 20" comes from an AI review (experiments/vlm_hallucination/
review20_current/review.json). This pack lets two people label the same
descriptions; the score step gives the error share and Cohen's kappa.

  pack   results/review_fixes/hallucination20/: images/ (the 20 review
         images, checked against docs/qwen3_vl_quality_manifest.json),
         annotator_A.csv and annotator_B.csv (both label all 20), guide.md.
  score  error shares per annotator and for the gold labels (A, or
         --gold after adjudication), before and after the grounding check,
         Cohen's kappa A vs B, and agreement of the gold labels with the AI
         review.

    .venv\\Scripts\\python.exe tool/review/hallucination20.py pack --images <folder with 01-original.jpg ...>
    .venv\\Scripts\\python.exe tool/review/hallucination20.py score

The images are made by tool/qwen_prepare_quality.py (see docs/qwen3_vl_quality_manifest.json).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tool"))
import vlm_answer_filter as answer_filter  # noqa: E402
from vlm_filter_eval import cohen_kappa  # noqa: E402

SOURCE = ROOT / "experiments/vlm_hallucination/review20_current"
MANIFEST = ROOT / "docs/qwen3_vl_quality_manifest.json"
OUT = ROOT / "results/review_fixes/hallucination20"
SENTENCE_LABELS = ("correct", "invented", "wrong_detail", "wrong_direction", "unsure")
ERRORS = ("invented", "wrong_detail", "wrong_direction")
OMISSION_LABELS = ("no", "yes")

GUIDE = """# Разметка 20 описаний сцен (Qwen3-VL 2B)

Откройте снимок `images/imgNN.jpg` (номер в колонке `image`) и прочитайте
описание. Размечайте независимо, не советуясь со вторым разметчиком.

**Строки `kind` = `sentence`** — одно предложение описания. В `label`:

* `correct` — всё, что утверждает предложение, видно на снимке;
* `invented` — назван объект или деталь, которых на снимке нет
  (выдуманный потолок, стена, люди, которых нет);
* `wrong_detail` — объект есть, но неверны число, цвет, материал, надпись,
  этаж или другой признак (бетон вместо металла, 3 окна вместо 6);
* `wrong_direction` — объект есть, но неверно указана сторона или положение
  (слева/справа/впереди, выше/ниже) относительно кадра;
* `unsure` — по снимку нельзя решить.

Если ошибок несколько, выберите первую по списку: invented, wrong_detail,
wrong_direction. Отрицания («людей нет») тоже проверяются.

**Строка `kind` = `answer`** — всё описание целиком (текст в `sentence`).
В `label`: `yes`, если описание не называет крупное препятствие или
опасность, которые отчётливо видны (лестница, яма, машина на пути, столб
прямо впереди); иначе `no`.

В `comment` можно пояснить решение.
"""


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def answers() -> list[dict]:
    rows = sorted(load(SOURCE / "responses.jsonl"), key=lambda r: r["image_index"])
    assert len(rows) == 20 and all(r["config"] == "v2" and r.get("served") for r in rows)
    return rows


def pack(args) -> int:
    manifest = {item["id"]: item for item in json.loads(MANIFEST.read_text(encoding="utf-8"))}
    out = args.out
    (out / "images").mkdir(parents=True, exist_ok=True)
    rows = []
    for r in answers():
        n = r["image_index"] + 1
        source = args.images / r["image"]
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if digest != manifest[n]["sha256"]:
            raise SystemExit(f"{source}: sha256 differs from the manifest")
        shutil.copyfile(source, out / "images" / f"img{n:02d}.jpg")
        for k, sentence in enumerate(answer_filter.sentences(r["served"]), 1):
            rows.append({"item": f"img{n:02d}-s{k:02d}", "image": f"img{n:02d}.jpg", "kind": "sentence",
                         "sentence": sentence})
        rows.append({"item": f"img{n:02d}-answer", "image": f"img{n:02d}.jpg", "kind": "answer",
                     "sentence": r["served"]})
    for name in ("annotator_A.csv", "annotator_B.csv"):
        with (out / name).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, ["item", "image", "kind", "sentence", "label", "comment"])
            writer.writeheader()
            for row in rows:
                writer.writerow({**row, "label": "", "comment": ""})
    (out / "guide.md").write_text(GUIDE, encoding="utf-8")
    sentences = sum(r["kind"] == "sentence" for r in rows)
    print(f"{out}: 20 images, {sentences} sentences; give the annotators guide.md, images/ and one sheet each")
    return 0


def read_labels(path: Path) -> dict[str, str]:
    labels = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            label = (row.get("label") or "").strip().lower()
            if not label:
                continue
            allowed = OMISSION_LABELS if row["kind"] == "answer" else SENTENCE_LABELS
            if label not in allowed:
                raise SystemExit(f"{path}: {label!r} for {row['item']} (use {', '.join(allowed)})")
            labels[row["item"]] = label
    return labels


def summary(labels: dict[str, str]) -> dict:
    rules = answer_filter.load_rules()
    per = []
    for r in answers():
        n = r["image_index"] + 1
        parts = answer_filter.sentences(r["served"])
        got = [labels.get(f"img{n:02d}-s{k:02d}") for k in range(1, len(parts) + 1)]
        if any(g is None for g in got):
            continue
        evidence = set(r.get("evidence") or [])
        removed = [bool((rule := answer_filter.matching_rule(s, "describe", rules, evidence))
                        and rule.startswith("grounding_")) for s in parts]
        per.append({"image": n, "labels": got, "removed": removed, "omission": labels.get(f"img{n:02d}-answer")})
    if not per:
        return {"annotated_answers": 0}

    def share(count):
        return {"answers": count, "of": len(per), "share": round(count / len(per), 4)}

    sentences = [(label, g) for a in per for label, g in zip(a["labels"], a["removed"])]
    removed = [label for label, g in sentences if g]
    return {
        "annotated_answers": len(per),
        "answers_with_any_error": share(sum(any(x in ERRORS for x in a["labels"]) for a in per)),
        "answers_with_invented_or_wrong_detail": share(
            sum(any(x in ("invented", "wrong_detail") for x in a["labels"]) for a in per)),
        "answers_with_wrong_direction": share(sum("wrong_direction" in a["labels"] for a in per)),
        "answers_with_error_after_grounding": share(
            sum(any(x in ERRORS and not g for x, g in zip(a["labels"], a["removed"])) for a in per)),
        "answers_with_omission": share(sum(a["omission"] == "yes" for a in per)),
        "sentences": len(sentences),
        "sentences_by_label": {label: sum(x == label for x, _ in sentences) for label in SENTENCE_LABELS},
        "grounding_removed": len(removed),
        "grounding_removed_errors": sum(x in ERRORS for x in removed),
        "grounding_removed_correct": sum(x == "correct" for x in removed),
        "error_answers": [a["image"] for a in per if any(x in ERRORS for x in a["labels"])],
    }


def score(args) -> dict:
    first = read_labels(args.a)
    report = {"A": summary(first)}
    if args.b.is_file():
        second = read_labels(args.b)
        report["B"] = summary(second)
        common = sorted(set(first) & set(second))
        sent = [i for i in common if "-s" in i]
        ans = [i for i in common if i.endswith("-answer")]

        def error(label):
            return "error" if label in ERRORS else "ok"

        by_answer_a, by_answer_b = {}, {}
        for i in sent:
            image = i.split("-")[0]
            by_answer_a[image] = by_answer_a.get(image, False) or first[i] in ERRORS
            by_answer_b[image] = by_answer_b.get(image, False) or second[i] in ERRORS
        images = sorted(by_answer_a)
        report["agreement"] = {
            "sentences": len(sent),
            "kappa_sentence_error": cohen_kappa([error(first[i]) for i in sent], [error(second[i]) for i in sent]),
            "kappa_sentence_labels": cohen_kappa([first[i] for i in sent], [second[i] for i in sent]),
            "answers": len(images),
            "kappa_answer_has_error": cohen_kappa([str(by_answer_a[i]) for i in images],
                                                  [str(by_answer_b[i]) for i in images]),
            "kappa_omission": cohen_kappa([first[i] for i in ans], [second[i] for i in ans]),
        }
    gold = read_labels(args.gold) if args.gold else first
    report["gold"] = "adjudicated" if args.gold else "annotator A"
    report["gold_summary"] = summary(gold)
    ai = json.loads((SOURCE / "review.json").read_text(encoding="utf-8"))
    ai_error = {r["image_id"] for r in ai["reviews"]
                if any(f["type"] in ("hallucination", "position_error") for f in r["findings"])}
    human_error = set(report["gold_summary"].get("error_answers", []))
    annotated = report["gold_summary"].get("annotated_answers", 0)
    if annotated:
        report["ai_review_vs_gold"] = {"ai_error_answers": sorted(ai_error), "human_error_answers": sorted(human_error),
                                       "both": len(ai_error & human_error), "ai_only": sorted(ai_error - human_error),
                                       "human_only": sorted(human_error - ai_error)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--images", type=Path, required=True, help="folder with 01-original.jpg ... 20-original.jpg")
    p.add_argument("--out", type=Path, default=OUT)
    s = sub.add_parser("score")
    s.add_argument("--a", type=Path, default=OUT / "annotator_A.csv")
    s.add_argument("--b", type=Path, default=OUT / "annotator_B.csv")
    s.add_argument("--gold", type=Path, help="adjudicated sheet (default: annotator A)")
    s.add_argument("--report", type=Path, default=OUT / "score.json")
    args = parser.parse_args(argv)
    if args.command == "pack":
        return pack(args)
    score(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
