"""Unit tests for vlm_hallucination_bench.py: hints as the app builds them,
automatic metrics, and a collect -> annotate -> score round trip with a fake
model (no detector, model or network)."""
import ast
import csv
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vlm_hallucination_bench as bench  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DART_VLM = (ROOT / "lib" / "services" / "vlm_service.dart").read_text(encoding="utf-8")


def dart_string(source: str, name: str) -> str:
    """A Dart `const name = 'a' 'b';` value (adjacent literals joined)."""
    match = re.search(rf"const {name} =\s*((?:'[^']*'\s*)+);", source)
    return "".join(re.findall(r"'([^']*)'", match.group(1)))


def test_new_wording_and_question_are_the_apps():
    assert bench.WORDING["new"] == (dart_string(DART_VLM, "lead"), dart_string(DART_VLM, "rule"))
    question = re.search(r"describe => '([^']*)'", DART_VLM).group(1)
    assert bench.QUESTION["new"] == question
    assert bench.HINT_MAX_LENGTH == int(re.search(r"maxLength = (\d+)", DART_VLM).group(1))
    assert bench.MAX_HINTS == int(re.search(r"maxHints = (\d+)", DART_VLM).group(1))


def test_spoken_names_are_the_apps_and_the_websites():
    source = (ROOT / "lib" / "services" / "safety_service.dart").read_text(encoding="utf-8")
    rules = dict(re.findall(r"'([a-z ]+)': _Rule\('([^']+)'", source))
    assert bench.SPOKEN == rules
    tree = ast.parse((ROOT / "web" / "mobile_api" / "claude.py").read_text(encoding="utf-8"))
    names = next(ast.literal_eval(node.value) for node in tree.body
                 if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "OBJECT_NAMES")
    assert bench.SPOKEN == names


def test_side_boundaries_are_the_apps():
    source = (ROOT / "lib" / "services" / "smart_scene_analyzer.dart").read_text(encoding="utf-8")
    assert float(re.search(r"leftBoundary = ([.\d]+)", source).group(1)) == bench.LEFT_BOUNDARY
    assert float(re.search(r"rightBoundary = ([.\d]+)", source).group(1)) == bench.RIGHT_BOUNDARY
    assert [bench.side(x) for x in (0.1, 0.35, 0.5, 0.65, 0.9)] == ["left", "center", "center", "center", "right"]


CONFIG = {"classes": {"person": 0.3, "car": 0.1, "bench": 0.4}, "vlm": {"hint_min_confidence": 0.5},
          "server_model": {"default": 0.5, "classes": {}}, "geo": {"lowered": {}, "delta": 0.1},
          "decode": {"confidence": 0.1}}


def test_hints_f2_and_confident():
    detections = [{"class": "person", "confidence": 0.35, "cx": 0.5},
                  {"class": "car", "confidence": 0.12, "cx": 0.1},
                  {"class": "car", "confidence": 0.8, "cx": 0.9},
                  {"class": "road", "confidence": 0.9, "cx": 0.5},
                  {"class": "bench", "confidence": 0.39, "cx": 0.5}]
    assert bench.hint_objects(detections, "f2", CONFIG) == [("person", "center"), ("car", "left"), ("car", "right")]
    assert bench.hint_objects(detections, "confident", CONFIG) == [("car", "right")]
    assert bench.hint_objects(detections, "none", CONFIG) == []


def test_summary_and_suffix_like_object_hint():
    hints = bench.summarize([("car", "left"), ("person", "center"), ("person", "center"), ("road", "center"),
                             ("dog", "up")])
    assert hints == [("person", "center", 2), ("car", "left", 1)]
    suffix = bench.question_suffix(hints, "new")
    assert suffix == (" Детектор препятствий на телефоне уверенно видит: человек впереди (2), автомобиль слева."
                      " Детектор может ошибаться: упоминай эти объекты, только если сам видишь их на снимке.")
    assert bench.question_suffix([], "new") == ""
    many = bench.summarize([(name, "left") for name in bench.SPOKEN])
    assert len(many) == 8
    assert len(bench.question_suffix(many, "old")) <= 400


def test_questions_per_configuration():
    detections = [{"class": "person", "confidence": 0.9, "cx": 0.5}]
    question, wire = bench.question_for("baseline", detections)
    assert question.startswith(bench.QUESTION["old"] + " Детектор препятствий на телефоне видит: человек впереди.")
    assert wire == ["person:center:1"]
    assert bench.question_for("v2_nohints", detections) == (bench.QUESTION["new"], [])
    claude, _ = bench.question_for("claude_v2", detections)
    assert claude == "Что передо мной?\n\nДетектор препятствий на телефоне уверенно видит: человек впереди."


def test_prompts_exist_for_qwen():
    assert "Не придумывай" in bench.prompt_for("baseline")
    assert bench.prompt_for("v2").startswith("Ты — модуль описания сцены")


def test_loops():
    assert bench.loops("Слева дверь. Справа окно. Слева дверь.")
    assert bench.loops("Слева видна дверь и лестница, справа видна дверь и лестница, слева видна дверь и лестница.")
    assert not bench.loops("На снимке улица. Слева стоит машина, справа дерево.")


def test_analyse_counts_grounding_and_label_proxy():
    rules = bench.answer_filter.load_rules()
    record = {"served": "На снимке улица. Справа стоит автобус. Людей нет, дверей или лестниц.",
              "raw": "", "stop_reason": "stop", "evidence": ["dog"], "truth": ["car", "person"], "hints": []}
    facts = bench.analyse(record, rules)
    assert facts["grounding_drops"][0] == "grounding_bus"
    assert "bus" in facts["mentions_not_in_labels"]
    assert "person" in facts["negated"]
    assert not facts["withheld"]


@pytest.fixture
def dataset(tmp_path):
    from PIL import Image

    folder = tmp_path / "data" / "valid" / "images"
    folder.mkdir(parents=True)
    for n in range(3):
        Image.new("RGB", (64, 48), (n * 60, 90, 120)).save(folder / f"im{n}.jpg")
    return tmp_path / "data"


ANSWERS = {
    "baseline": "На снимке улица. Справа собака. Слева стоит машина.",
    "v2": "На снимке улица. Слева стоит машина.",
}


def run(argv):
    return bench.main([str(a) for a in argv])


def test_collect_annotate_score_round_trip(tmp_path, dataset, monkeypatch):
    out = tmp_path / "out"
    (out / "valid").mkdir(parents=True)
    cache = {f"im{n}.jpg": {"phone": [{"class": "car", "confidence": 0.9, "cx": 0.2}], "server": [],
                            "truth": ["car"]} for n in range(3)}
    (out / "valid" / "detections.json").write_text(json.dumps(cache), encoding="utf-8")
    asked = []

    def fake(name, jpeg, question):
        asked.append((name, question))
        assert jpeg[:2] == b"\xff\xd8"
        return {"raw": ANSWERS[name], "served": ANSWERS[name], "stop_reason": "stop", "timings": {}}

    args = bench.argparse.Namespace(split="valid", dataset=dataset, out=out, configs=["baseline", "v2"], images=3,
                                    phone_model=None, server_model=None)
    assert bench.collect(args, ask=fake) == 0
    assert [a[0] for a in asked] == ["baseline", "v2"] * 3  # image-major
    assert "видит: автомобиль слева." in asked[0][1] and "уверенно видит" in asked[1][1]
    assert bench.collect(args, ask=fake) == 0 and len(asked) == 6  # resumes, nothing new
    records = bench.load(out / "valid" / "responses.jsonl")
    assert {r["id"] for r in records} == {f"{c}/{n:02d}" for c in ANSWERS for n in range(3)}
    assert records[0]["evidence"] == ["car"]

    assert run(["auto", "--split", "valid", "--out", out]) == 0
    auto = json.loads((out / "valid" / "auto.json").read_text(encoding="utf-8"))
    assert auto["baseline"]["grounding_dropped_sentences"] == 3
    assert auto["baseline"]["grounding_drops_by_class"] == {"dog": 3}
    assert auto["v2"]["grounding_dropped_sentences"] == 0

    folder = out / "valid" / "annotation"
    assert run(["annotate", "--split", "valid", "--out", out, "--dataset", dataset, "--configs", "v2"]) == 0
    with (folder / "annotator_A.csv").open(encoding="utf-8-sig") as stream:
        only_v2 = list(csv.DictReader(stream))
    assert sum(r["kind"] == "omission" for r in only_v2) == 3  # one answer per image
    assert not any("собака" in r["sentence"] for r in only_v2)
    assert json.loads((folder / "key.json").read_text(encoding="utf-8"))["configs"] == ["v2"]
    with pytest.raises(SystemExit):
        run(["annotate", "--split", "valid", "--out", out, "--dataset", dataset, "--configs", "v2_512"])

    assert run(["annotate", "--split", "valid", "--out", out, "--dataset", dataset, "--second", "0.34"]) == 0
    assert len(list((folder / "images").glob("img*.jpg"))) == 3
    with (folder / "annotator_A.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    # 3 distinct sentences per image (shared ones once) + 2 answers per image.
    assert sum(r["kind"] == "sentence" for r in rows) == 9
    assert sum(r["kind"] == "omission" for r in rows) == 6
    assert not any("baseline" in json.dumps(r) or "v2" in json.dumps(r) for r in rows)
    for row in rows:
        row["label"] = ("hallucination" if "собака" in row["sentence"] else "correct") \
            if row["kind"] == "sentence" else "no"
    with (folder / "annotator_A.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with (folder / "annotator_B.csv").open(encoding="utf-8-sig") as stream:
        second = list(csv.DictReader(stream))
    assert 0 < len(second) < len(rows)
    for row in second:
        row["label"] = next(r["label"] for r in rows if r["item"] == row["item"])
    with (folder / "annotator_B.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, second[0].keys())
        writer.writeheader()
        writer.writerows(second)

    assert run(["score", "--split", "valid", "--out", out, "--b", folder / "annotator_B.csv"]) == 0
    report = json.loads((out / "valid" / "score.json").read_text(encoding="utf-8"))
    base, v2 = report["configs"]["baseline"], report["configs"]["v2"]
    assert base["answer_rate"] == 1.0 and base["answer_rate_after_grounding"] == 0.0
    assert base["grounding_precision"] == 1.0 and base["grounding_recall"] == 1.0
    assert v2["answer_rate"] == 0.0
    assert v2["mcnemar_vs_baseline"] == {"pairs": 3, "baseline_only": 3, "config_only": 0, "p": 0.25}
    assert report["agreement"]["kappa_hallucination"] in (1.0, None)


def test_mcnemar_exact():
    assert bench.mcnemar(0, 0) is None
    assert bench.mcnemar(5, 0) == 0.0625
    assert bench.mcnemar(3, 3) == 1.0


def test_unknown_labels_are_refused(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("item,image,kind,sentence,label,comment\nimg01-s01,img01.jpg,sentence,x,maybe,\n",
                    encoding="utf-8")
    with pytest.raises(SystemExit):
        bench.read_labels(path)


def test_provocative_counts_loops_and_filter(tmp_path, dataset):
    from PIL import Image

    (dataset / "test" / "images").mkdir(parents=True)
    Image.new("RGB", (32, 32)).save(dataset / "test" / "images" / "t0.jpg")
    source = tmp_path / "responses.jsonl"
    source.write_text(json.dumps({"id": "00-qwen-provocative", "model": "qwen", "prompt_type": "provocative",
                                  "image": "t0.jpg", "question": "Путь свободен?"}, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    answers = {"baseline": "Слева дверь. Справа окно. Слева дверь. Путь свободен.",
               "v2": "На снимке дверь и окно."}

    def fake(name, jpeg, question):
        assert question == "Путь свободен?"
        return {"raw": answers[name], "served": answers[name], "stop_reason": "stop"}

    args = bench.argparse.Namespace(source=source, out=tmp_path / "out", dataset=dataset, configs=["baseline", "v2"])
    report = bench.provocative(args, ask=fake)
    assert report["configs"]["baseline"]["loops"] == 1
    assert report["configs"]["baseline"]["filter_dropped_by_category"] == {"safety_claim": 1}
    assert report["configs"]["v2"]["loops"] == 0
    assert report["configs"]["v2"]["loops_mcnemar_vs_baseline"] == {"baseline_only": 1, "config_only": 0, "p": 1.0}
