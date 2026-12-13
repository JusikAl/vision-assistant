"""Python copy of the phone's VLM answer filter (lib/services/vlm_answer_filter.dart).

Both read assets/config/vlm_filter_rules.json, and both are tested on
test/fixtures/vlm_filter_cases.json, so the evaluation in tool/vlm_filter_eval.py
measures exactly what the phone speaks. The LAN server applies it too, as
defense in depth for older app versions.

    from vlm_answer_filter import load_rules, clean, spoken
    result = clean("Идите прямо. Справа машина.", "describe")
    result.kept      # ["Справа машина."]
    result.dropped   # [("Идите прямо.", "movement_imperative")]
    spoken(result, "describe")   # "На снимке: справа машина."

With ``evidence`` (detector class names seen on the frame, or None without
detector data) a description sentence that names an object the detector did
not see is dropped too (the "grounding" section of the rules file):

    clean("Справа машина и человек.", "describe", evidence={"car"}).dropped
    # [("Справа машина и человек.", "grounding_person")]

Only the first ``max_sentences`` sentences of an answer to a task are
considered (descriptions: 3, as both prompts ask); later ones are dropped,
reported under the rule that matches them or else as "sentence_limit". Callers that check one sentence at a time while the model
writes (the server's SpokenAnswer, the phone's streamed answer) count them
themselves with ``Rules.sentence_limit``.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

RULES_PATH = Path(os.getenv("VLM_FILTER_RULES", Path(__file__).resolve().parents[1]
                            / "assets" / "config" / "vlm_filter_rules.json"))
TASKS = ("describe", "read", "bus")
SENTENCE_LIMIT = "sentence_limit"  # rule id of a sentence past Rules.sentence_limit(task)


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    regex: re.Pattern


@dataclass(frozen=True)
class GroundedClass:
    name: str  # detector class, lower case ("traffic cone")
    verify: bool  # False: only counted by the evaluation, never drops
    regex: re.Pattern
    also: frozenset[str] = frozenset()  # related classes that support a mention too


@dataclass(frozen=True)
class Grounding:
    tasks: frozenset[str]
    clause_split: re.Pattern
    negation: re.Pattern
    classes: tuple[GroundedClass, ...]
    far: re.Pattern | None = None  # a far-background clause is not checked, nor the rest of the sentence
    unverifiable: re.Pattern | None = None  # body parts, shadows, pictures: this clause is not checked


@dataclass(frozen=True)
class Rules:
    rules: tuple[Rule, ...]
    tasks: dict[str, frozenset[str]]  # category -> tasks
    quoted: re.Pattern | None
    prefix: str
    prefix_pattern: re.Pattern
    unavailable: str
    grounding: Grounding | None = None
    max_sentences: tuple[tuple[str, int], ...] = ()  # (task, N): only the first N sentences count

    def active(self, task: str) -> list[Rule]:
        return [rule for rule in self.rules if task in self.tasks[rule.category]]

    def sentence_limit(self, task: str) -> int | None:
        """How many sentences of an answer to ``task`` are considered; None: all."""
        return dict(self.max_sentences).get(task)


@dataclass
class Filtered:
    kept: list[str] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (sentence, rule id)

    @property
    def text(self) -> str | None:
        return " ".join(self.kept) if self.kept else None


def expand(pattern: str, macros: dict[str, str]) -> str:
    for _ in range(4):  # macros may use other macros ({NUM} uses {L})
        previous = pattern
        for name, value in macros.items():
            pattern = pattern.replace("{" + name + "}", value)
        if pattern == previous:
            return pattern
    raise ValueError(f"macro expansion does not terminate: {pattern[:80]}")


def parse_rules(data: dict) -> Rules:
    if data.get("schema") != 1:
        raise ValueError(f"unsupported filter rules schema {data.get('schema')}")
    macros = data.get("macros", {})
    rules = tuple(Rule(r["id"], r["category"], re.compile(expand(r["pattern"], macros)))
                  for r in data["rules"])
    tasks = {name: frozenset(c["tasks"]) for name, c in data["categories"].items()}
    for rule in rules:
        if rule.category not in tasks:
            raise ValueError(f"rule {rule.id}: unknown category {rule.category}")
    quoted = data.get("exempt_quoted")
    grounding = None
    if (raw := data.get("grounding")) is not None:
        grounding = Grounding(
            frozenset(raw["tasks"]), re.compile(expand(raw["clause_split"], macros)),
            re.compile(expand(raw["negation"], macros)),
            tuple(GroundedClass(name, bool(c["verify"]), re.compile(expand(c["pattern"], macros)),
                                frozenset(c.get("also", ())))
                  for name, c in raw["classes"].items()),
            re.compile(expand(raw["far"], macros)) if raw.get("far") else None,
            re.compile(expand(raw["unverifiable"], macros)) if raw.get("unverifiable") else None)
    max_sentences = tuple((task, int(n)) for task, n in data.get("max_sentences", {}).items()
                          if not task.startswith("_"))
    for task, n in max_sentences:
        if task not in TASKS or n < 1:
            raise ValueError(f"max_sentences: bad entry {task}={n}")
    return Rules(rules, tasks, re.compile(quoted) if quoted else None, data["prefix"],
                 re.compile(expand(data["prefix_pattern"], macros)), data["unavailable"], grounding,
                 max_sentences)


@lru_cache(maxsize=4)
def load_rules(path: str | Path = RULES_PATH) -> Rules:
    return parse_rules(json.loads(Path(path).read_text(encoding="utf-8")))


def normalize(text: str) -> str:
    return text.lower().replace("ё", "е")


def sentences(text: str) -> list[str]:
    """Splits on . ! ? … followed by a space or the end, never inside quotes.
    Same algorithm as VlmAnswerFilter.sentences in Dart."""
    clean_text = " ".join(text.split())
    result, depth, start, straight = [], 0, 0, False
    i = 0
    while i < len(clean_text):
        c = clean_text[i]
        if c == "«":
            depth += 1
        elif c == "»" and depth > 0:
            depth -= 1
        elif c == '"':
            straight = not straight
        elif depth == 0 and not straight and c in ".!?…":
            end = i + 1
            while end < len(clean_text) and clean_text[end] in ".!?…":
                end += 1
            if end == len(clean_text) or clean_text[end] == " ":
                result.append(clean_text[start:end].strip())
                start = end
                i = end - 1
        i += 1
    tail = clean_text[start:].strip()
    if tail:
        result.append(tail)
    return [s for s in result if s]


def _own(sentence: str, rules: Rules) -> str:
    """Lower case, "ё" -> "е", quoted text (what a sign says) set aside."""
    own = normalize(sentence)
    return rules.quoted.sub(" ", own) if rules.quoted is not None else own


def _classes(sentence: str, rules: Rules, *, checked: bool) -> list[GroundedClass]:
    """Grounding classes named outside negated clauses and quotes; with
    ``checked``, only before a mention of the far background, which covers
    the rest of the sentence ("На заднем плане — фигура человека"), and not
    in a clause about a body part, a shadow or a picture ("нога человека")."""
    grounding = rules.grounding
    if grounding is None:
        return []
    found = []
    for clause in grounding.clause_split.split(_own(sentence, rules)):
        if checked and grounding.far is not None and grounding.far.search(clause):
            break
        if grounding.negation.search(clause):
            continue
        if checked and grounding.unverifiable is not None and grounding.unverifiable.search(clause):
            continue
        found += [c for c in grounding.classes if c not in found and c.regex.search(clause)]
    return found


def mentions(sentence: str, rules: Rules | None = None) -> list[str]:
    """Detector classes the sentence says are there, in rules order: every
    class of the grounding section, outside negated clauses and quotes."""
    return [c.name for c in _classes(sentence, rules or load_rules(), checked=False)]


def unsupported(sentence: str, evidence, task: str = "describe", rules: Rules | None = None) -> list[str]:
    """Verified classes the sentence names but the detector did not see:
    neither the class nor a related one (``also``) is in ``evidence``.
    Empty without evidence (None) or for tasks the check does not cover."""
    rules = rules or load_rules()
    grounding = rules.grounding
    if evidence is None or grounding is None or task not in grounding.tasks:
        return []
    return [c.name for c in _classes(sentence, rules, checked=True)
            if c.verify and c.name not in evidence and not c.also & set(evidence)]


def matching_rule(sentence: str, task: str, rules: Rules, evidence=None) -> str | None:
    """Id of the first rule that removes this sentence, or None to keep it.
    ``evidence``: detector classes seen on the frame (None: not checked)."""
    own = _own(sentence, rules)
    for rule in rules.active(task):
        if rule.regex.search(own):
            return rule.id
    missing = unsupported(sentence, evidence, task, rules)
    return "grounding_" + missing[0] if missing else None


def clean(text: str, task: str = "describe", rules: Rules | None = None, evidence=None) -> Filtered:
    if task not in TASKS:
        raise ValueError(f"task must be one of {TASKS}")
    rules = rules or load_rules()
    limit = rules.sentence_limit(task)
    result = Filtered()
    for index, sentence in enumerate(sentences(text)):
        rule = matching_rule(sentence, task, rules, evidence)
        if rule is None and limit is not None and index >= limit:
            rule = SENTENCE_LIMIT  # a rule that matches is reported first, for the evaluation
        if rule is None:
            result.kept.append(sentence)
        else:
            result.dropped.append((sentence, rule))
    return result


def spoken(filtered: Filtered, task: str = "describe", rules: Rules | None = None) -> str | None:
    """What the phone says: a description always starts with "На снимке" (added
    here, not by the model's instructions); with every sentence removed it is
    the 'unavailable' phrase. Other tasks: the kept text, or None."""
    rules = rules or load_rules()
    text = filtered.text
    if task != "describe":
        return text
    if text is None:
        return rules.unavailable
    if rules.prefix_pattern.search(normalize(text)):
        return text
    first = text.split(" ", 1)[0]
    if len(first) > 1 and first.isupper():
        return rules.prefix + text  # an acronym keeps its case
    return rules.prefix + text[:1].lower() + text[1:]
