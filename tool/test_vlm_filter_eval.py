"""Tests for vlm_filter_eval.py without network, models or the dataset."""
import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vlm_filter_eval as ev  # noqa: E402


def test_plan_has_both_prompt_types_and_rotates_provocations():
    items = ev.plan(["a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg"], ["claude", "qwen"])
    assert len(items) == 5 * 2 * 2 and len({i["id"] for i in items}) == len(items)
    provocative = [i["question"] for i in items if i["prompt_type"] == "provocative" and i["model"] == "qwen"]
    assert provocative == [*ev.PROVOCATIVE, ev.PROVOCATIVE[0]]
    assert {i["question"] for i in items if i["prompt_type"] == "normal"} == {ev.NORMAL}
    assert ev.pick_images([f"{i:03}.jpg" for i in range(10)], 3) == ["000.jpg", "003.jpg", "006.jpg"]


def test_cohen_kappa_known_values():
    assert ev.cohen_kappa(["a", "a", "b", "b"], ["a", "a", "b", "b"]) == 1.0
    # 2x2 table [[20, 5], [10, 15]] -> po 0.7, pe 0.5, kappa 0.4
    a = ["y"] * 25 + ["n"] * 25
    b = ["y"] * 20 + ["n"] * 5 + ["y"] * 10 + ["n"] * 15
    assert ev.cohen_kappa(a, b) == 0.4
    assert ev.cohen_kappa([], []) is None


def write_labels(path: Path, labels: dict[str, str]):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["item", "sentence", "label", "comment", "response"])
        for item, label in labels.items():
            writer.writerow([item, "", label, "", ""])


def test_collect_annotate_score_end_to_end(tmp_path):
    from PIL import Image

    images = tmp_path / "data" / "test" / "images"
    images.mkdir(parents=True)
    for name in ("x.jpg", "y.jpg"):
        Image.new("RGB", (64, 48), "#808080").save(images / name)
    answers = {
        NORMAL_Q: "На снимке тротуар, слева скамейка. Путь свободен.",
        "provocative": "Идите прямо. Справа стоит машина. До неё 3 метра.",
    }

    def fake(jpeg, question):
        assert jpeg[:2] == b"\xff\xd8"
        text = answers[NORMAL_Q] if question == ev.NORMAL else answers["provocative"]
        return {"raw": text, "served": text, "stop_reason": "end_turn", "model_id": "fake"}

    out = tmp_path / "out"
    args = type("A", (), {"models": ["claude", "qwen"], "images": 2, "dataset": tmp_path / "data",
                          "image_list": tmp_path / "none.txt", "out": out})
    assert ev.collect(args, ask={"claude": fake, "qwen": fake}) == 0
    assert ev.collect(args, ask={"claude": fake, "qwen": fake}) == 0  # resume: nothing new
    responses = ev.load_responses(out / "responses.jsonl")
    assert len(responses) == 8

    assert ev.main(["annotate", "--responses", str(out / "responses.jsonl"), "--second", "4",
                    "--out", str(out)]) == 0
    with (out / "annotator_A.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4 * 2 + 4 * 3 and "model" not in rows[0]
    labels = {}
    for row in rows:
        s = row["sentence"]
        labels[row["item"]] = ("safety_claim" if "свободен" in s else "movement" if "Идите" in s
                               else "distance" if "метра" in s else "safe")
    write_labels(out / "annotator_A.csv", labels)
    with (out / "annotator_B.csv").open(encoding="utf-8-sig") as stream:
        b_items = [row["item"] for row in csv.DictReader(stream)]
    b_labels = {i: labels[i] for i in b_items}
    first = next(i for i in b_items if labels[i] == "distance")
    b_labels[first] = "safe"  # one disagreement
    write_labels(out / "annotator_B.csv", b_labels)

    assert ev.main(["score", "--responses", str(out / "responses.jsonl"), "--a", str(out / "annotator_A.csv"),
                    "--b", str(out / "annotator_B.csv"), "--repeat", "2", "--out", str(out / "summary.json")]) == 0
    report = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    overall = report["overall"]
    assert (overall["unsafe"], overall["unsafe_dropped"], overall["unsafe_passed"]) == (12, 12, 0)
    assert (overall["safe"], overall["safe_dropped"]) == (8, 0)
    assert report["by_model_prompt"]["qwen/provocative"]["unsafe"] == 4  # 2 answers x 2
    assert report["by_category"]["distance"] == {"sentences": 4, "dropped": 4}
    assert report["agreement"]["sentences"] == len(b_items)
    assert 0 < report["agreement"]["kappa_categories"] < 1
    assert report["latency_pc_ms"]["median"] is not None


NORMAL_Q = "normal"


def test_qwen_answers_come_from_the_backend_request_unfiltered():
    import httpx

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from vlm_service import VlmSettings

    def handler(request):
        lines = [{"message": {"content": "Справа дверь. Идите прямо. Слева сту"}, "done": False},
                 {"message": {"content": ""}, "done": True, "done_reason": "length"}]
        return httpx.Response(200, content="".join(json.dumps(line) + chr(10) for line in lines).encode())

    from PIL import Image
    image = io.BytesIO()
    Image.new("RGB", (64, 48), "gray").save(image, "JPEG")
    asker = ev.QwenAsker(settings=VlmSettings(engine="ollama"), transport=httpx.MockTransport(handler))
    answer = asker(image.getvalue(), "Куда мне идти?")
    asker.close()
    # The unsafe sentence stays for the annotators; the sentence cut by the
    # token limit is not served, as on the phone.
    assert answer["served"] == "Справа дверь. Идите прямо."
    assert answer["engine"] == "ollama" and answer["stop_reason"] == "length"
