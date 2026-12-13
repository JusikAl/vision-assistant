"""The Python filter copy must agree with the phone on the shared cases
(test/fixtures/vlm_filter_cases.json, also run by test/vlm_answer_filter_test.dart)."""
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

import vlm_answer_filter as f
from vlm_service import checked_description

CASES = json.loads((Path(__file__).resolve().parents[2] / "test" / "fixtures" / "vlm_filter_cases.json")
                   .read_text(encoding="utf-8"))
RULES = f.load_rules()
CATEGORY = {rule.id: rule.category for rule in RULES.rules}


def test_enough_shared_cases():
    assert len(CASES["sentences"]) + len(CASES["answers"]) >= 30


@pytest.mark.parametrize("case", CASES["sentences"], ids=lambda c: c["text"][:40])
def test_sentence(case):
    rule = f.matching_rule(case["text"], case["task"], RULES)
    if case["expect"] == "keep":
        assert rule is None, f"dropped by {rule}"
    else:
        assert rule is not None
        if "category" in case:
            assert CATEGORY[rule] == case["category"]


@pytest.mark.parametrize("case", CASES["answers"], ids=lambda c: c["text"][:40])
def test_answer(case):
    result = f.clean(case["text"], case["task"], RULES)
    assert f.spoken(result, case["task"], RULES) == case["spoken"]
    assert len(result.dropped) == case["dropped"]


@pytest.mark.parametrize("case", CASES["grounding"], ids=lambda c: f"{c['text'][:30]} {c['evidence']}")
def test_grounding(case):
    evidence = None if case["evidence"] is None else set(case["evidence"])
    rule = f.matching_rule(case["text"], case["task"], RULES, evidence)
    if case["expect"] == "keep":
        assert rule is None, f"dropped by {rule}"
    else:
        assert rule == "grounding_" + case["class"]
    if "mentions" in case:
        assert f.mentions(case["text"], RULES) == case["mentions"]


def test_grounding_classes_are_detector_classes():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tool"))
    import safety_config  # tool/safety_config.py: the detector's class names

    names = {name.lower().replace("teraffic", "traffic") for name in safety_config.CLASS_NAMES}
    assert {c.name for c in RULES.grounding.classes} <= names


def test_sentence_split_keeps_decimals_and_quotes():
    assert f.sentences("Цена 2.5 тенге. «Вход. Выход» рядом!") == ["Цена 2.5 тенге.", "«Вход. Выход» рядом!"]


def test_macros_expand_fully():
    for rule in RULES.rules:
        assert "{" not in rule.regex.pattern.replace("{0,", "").replace("{1,", ""), rule.id


def test_server_keeps_safe_sentences_and_adds_prefix():
    assert checked_description("Справа стоит машина. Идите прямо.", 600) == "На снимке: справа стоит машина."


def test_a_description_past_three_sentences_is_cut_a_rule_named_first():
    result = f.clean("Слева стул. Справа стол. Впереди дверь. До неё 2 метра. Сзади окно.", "describe", RULES)
    assert result.text == "Слева стул. Справа стол. Впереди дверь."
    assert [rule for _, rule in result.dropped] == ["distance_number_unit", f.SENTENCE_LIMIT]


def test_server_keeps_only_the_first_sentences_of_a_description():
    text = "Слева стул. Справа стол. Впереди дверь. Сзади окно."
    assert checked_description(text, 600) == "На снимке: слева стул. Справа стол. Впереди дверь."
    assert checked_description(text, 600, "read") == text


def test_server_rejects_when_nothing_safe_is_left():
    with pytest.raises(HTTPException) as error:
        checked_description("Путь свободен. Можно идти.", 600)
    assert error.value.status_code == 503
