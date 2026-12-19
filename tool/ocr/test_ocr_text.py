import json
from pathlib import Path

import ocr_text

CASES = json.loads((Path(__file__).parents[2] / "test/fixtures/ocr_text_cases.json").read_text(encoding="utf-8"))


def test_clean():
    for case in CASES["clean"]:
        assert ocr_text.clean(case["text"]) == case["expect"], case["note"]


def test_phrases():
    for case in CASES["phrases"]:
        assert ocr_text.phrases(case["lines"]) == case["phrases"], case["note"]
