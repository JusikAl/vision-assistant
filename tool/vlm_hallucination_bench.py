"""Hallucination bench for scene descriptions: which prompt, sampling and
detector hints make the VLM invent fewer objects, and how much the grounding
check (assets/config/vlm_filter_rules.json, "grounding") removes.

Configurations (a description of the same 60 images each):

    baseline     old prompt (tool/vlm_prompts/qwen_v1.txt), presence penalty 0,
                 256 image tokens, hints at the warning (F2) thresholds with
                 the old wording ("must not contradict this list")
    sampling     baseline + presence penalty 1.5 (Qwen's recommendation)
    v2           new prompt (backend/prompts/scene_description.txt), penalty
                 1.5, hints only at confidence >= 0.5 with the new wording
                 ("the detector can be wrong")
    v2_nohints   v2 without hints
    v2_512       v2 with 512 image tokens
    claude_v1 / claude_v2   the website's Claude call with the old / new
                 prompt and hints (web venv and the user's own credentials)

Steps:

1. collect   Detector data first (cached in detections.json): the phone's
             YOLO through the app's Dart preprocessing (build/yolo_bridge.exe)
             at the decoder floor 0.10, and the server's YOLO at 640 px
             (backend/vlm_evidence.py). Then one answer per image and
             configuration, in image-major order so that drift hits every
             configuration alike; llama-server is restarted only when the
             number of image tokens changes. Resumable.
2. auto      Metrics that need no labels: loops (a sentence repeated),
             answers cut by the token limit, length, latency, sentences the
             grounding check removes (per class), mentions of detector classes
             that the dataset labels do not contain (a rough proxy), lists of
             absent objects.
3. annotate  Blind sheets for two human annotators: one row per distinct
             sentence of an image (configurations mixed and hidden), plus one
             row per answer for omissions; annotator B gets ~30 % of the
             images. The images are copied as the model saw them.
4. score     Per configuration: answers with a hallucination, hallucinated
             sentences, omissions, before and after the grounding check;
             grounding precision and recall; exact McNemar test against the
             baseline (paired by image); Cohen's kappa between A and B.

    .venv\\Scripts\\python.exe tool/vlm_hallucination_bench.py collect --split valid
    .venv\\Scripts\\python.exe tool/vlm_hallucination_bench.py auto --split valid
    web\\.venv\\Scripts\\python.exe tool/vlm_hallucination_bench.py collect --split valid --configs claude_v1 claude_v2
    python tool/vlm_hallucination_bench.py annotate --split test --configs baseline v2
    python tool/vlm_hallucination_bench.py score --split test --b experiments/vlm_hallucination/test/annotation/annotator_B.csv

Develop on --split valid; run --split test (60 images of the pHash-cleaned
test, tool/quality/test_clean.txt) once, with the settings fixed.
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import io
import json
import math
import random
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import safety_config  # noqa: E402
import vlm_answer_filter as answer_filter  # noqa: E402
from vlm_filter_eval import (  # noqa: E402
    DEFAULT_DATASET, cohen_kappa, jpeg_for_model, percentile, pick_images, served_text, website_claude_module)

OUT = ROOT / "experiments" / "vlm_hallucination"
PROMPTS = ROOT / "tool" / "vlm_prompts"
TASK = "describe"

CONFIGS = {
    "baseline": {"model": "qwen", "prompt": "v1", "presence_penalty": 0.0, "image_tokens": 256,
                 "hints": "f2", "wording": "old"},
    "sampling": {"model": "qwen", "prompt": "v1", "presence_penalty": 1.5, "image_tokens": 256,
                 "hints": "f2", "wording": "old"},
    "v2": {"model": "qwen", "prompt": "v2", "presence_penalty": 1.5, "image_tokens": 256,
           "hints": "confident", "wording": "new"},
    "v2_nohints": {"model": "qwen", "prompt": "v2", "presence_penalty": 1.5, "image_tokens": 256,
                   "hints": "none", "wording": "new"},
    "v2_512": {"model": "qwen", "prompt": "v2", "presence_penalty": 1.5, "image_tokens": 512,
               "hints": "confident", "wording": "new"},
    "claude_v1": {"model": "claude", "prompt": "v1", "hints": "f2", "wording": "old"},
    "claude_v2": {"model": "claude", "prompt": "v2", "hints": "confident", "wording": "new"},
}
QWEN_CONFIGS = [name for name, c in CONFIGS.items() if c["model"] == "qwen"]

# The app's describe question (VlmTask.describe.question) and the website's.
QUESTION = {"old": "Опиши видимое окружение на русском языке в 2–4 предложениях.",
            "new": "Кратко опиши, что видно на снимке."}
CLAUDE_QUESTION = "Что передо мной?"
# ObjectHint.questionSuffix (lead, rule) and the website's objects_text lead.
WORDING = {
    "old": (" Детектор препятствий на телефоне видит: ",
            " Описание не должно противоречить этому списку; не добавляй объектов, которых не видно."),
    "new": (" Детектор препятствий на телефоне уверенно видит: ",
            " Детектор может ошибаться: упоминай эти объекты, только если сам видишь их на снимке."),
}
CLAUDE_LEAD = {"old": "\n\nДетектор препятствий на телефоне видит: ",
               "new": "\n\nДетектор препятствий на телефоне уверенно видит: "}
# SafetyService._rules: the warning classes and their spoken names.
SPOKEN = {
    "stairs": "лестница", "manhole": "люк", "car": "автомобиль", "bus": "автобус", "truck": "грузовик",
    "motorcycle": "мотоцикл", "bike": "велосипед", "electrical pole": "столб", "traffic cone": "дорожный конус",
    "guard rail": "ограждение", "traffic barrel": "дорожное ограждение", "person": "человек", "dog": "собака",
    "tree": "дерево", "dustbin": "мусорный бак", "bench": "скамейка", "fire hydrant": "гидрант",
    "plant pot": "цветочный горшок", "electrical box": "электрический шкаф", "chair": "стул",
    "bicycle rack": "велосипедная стойка",
}
SIDE_WORD = {"left": "слева", "right": "справа", "center": "впереди"}
LEFT_BOUNDARY, RIGHT_BOUNDARY = 0.35, 0.65  # SmartSceneAnalyzer
MAX_HINTS = 8
HINT_MAX_LENGTH = 400
LABELS = ("correct", "hallucination", "unsure")
OMISSION_LABELS = ("no", "yes")


# ---------------------------------------------------------------- hints

def side(cx: float) -> str:
    """SmartSceneAnalyzer.side for a new track: cx is the box centre, 0..1."""
    return "left" if cx < LEFT_BOUNDARY else "right" if cx > RIGHT_BOUNDARY else "center"


def hint_objects(detections: list[dict], mode: str, config: dict | None = None) -> list[tuple[str, str]]:
    """(class, side) of the boxes the app would report: confirmed tracks are
    boxes at the class's warning threshold ("f2"), or also at the VLM hint
    confidence ("confident", lib/core/safety_config.dart vlmHintMinConfidence)."""
    if mode == "none":
        return []
    config = config or safety_config.load_config()
    floor = config.get("vlm", {}).get("hint_min_confidence", 0.5) if mode == "confident" else 0.0
    objects = []
    for d in detections:
        threshold = safety_config.class_threshold(config, d["class"])
        if threshold is not None and d["confidence"] >= max(threshold, floor):
            objects.append((d["class"], side(d["cx"])))
    return objects


def summarize(objects: list[tuple[str, str]]) -> list[tuple[str, str, int]]:
    """ObjectHint.summarize: (class, side, count), objects ahead first."""
    counts: dict[tuple[str, str], int] = {}
    for name, where in objects:
        if name in SPOKEN and where in SIDE_WORD:
            counts[(name, where)] = counts.get((name, where), 0) + 1
    hints = [(name, where, min(max(n, 1), 9)) for (name, where), n in counts.items()]
    hints.sort(key=lambda h: (0 if h[1] == "center" else 1, -h[2], f"{h[0]}:{h[1]}:{h[2]}"))
    return hints[:MAX_HINTS]


def spoken_hint(hint: tuple[str, str, int]) -> str:
    name, where, count = hint
    return f"{SPOKEN[name]} {SIDE_WORD[where]}" + (f" ({count})" if count > 1 else "")


def question_suffix(hints, wording: str) -> str:
    """ObjectHint.questionSuffix with the old or the new wording."""
    lead, rule = WORDING[wording]
    parts = []
    for hint in hints:
        if len(lead) + len(", ".join([*parts, spoken_hint(hint)])) + 1 + len(rule) > HINT_MAX_LENGTH:
            break
        parts.append(spoken_hint(hint))
    return f"{lead}{', '.join(parts)}.{rule}" if parts else ""


def question_for(config_name: str, detections: list[dict]) -> tuple[str, list[str]]:
    """The question the configuration sends and its hints (website wire form)."""
    c = CONFIGS[config_name]
    hints = summarize(hint_objects(detections, c["hints"]))
    wire = [f"{n}:{s}:{k}" for n, s, k in hints]
    if c["model"] == "claude":
        listed = ", ".join(spoken_hint(h) for h in hints)
        return CLAUDE_QUESTION + (f"{CLAUDE_LEAD[c['wording']]}{listed}." if hints else ""), wire
    return QUESTION[c["wording"]] + question_suffix(hints, c["wording"]), wire


def prompt_for(config_name: str) -> str:
    c = CONFIGS[config_name]
    if c["model"] == "claude":
        return ((PROMPTS / "claude_v1.txt").read_text(encoding="utf-8").strip() if c["prompt"] == "v1"
                else website_claude_module().SCENE_PROMPT)
    if c["prompt"] == "v1":
        return (PROMPTS / "qwen_v1.txt").read_text(encoding="utf-8")
    return (ROOT / "backend" / "prompts" / "scene_description.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------- collect

def split_dir(args) -> Path:
    return args.out / args.split


def choose_images(args) -> list[str]:
    if args.split == "test":
        names = [line.strip() for line in (ROOT / "tool" / "quality" / "test_clean.txt").read_text(
            encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    else:
        names = sorted(p.name for p in (args.dataset / args.split / "images").iterdir()
                       if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    return pick_images(names, args.images)


def detector_data(args, images: list[str]) -> dict:
    """Per image: the phone's boxes (Dart preprocessing, TFLite, floor 0.10),
    the server YOLO's classes (640 px, 0.10) and the dataset's label classes.
    Cached; the Claude run (web venv, no detector) needs the cache."""
    path = split_dir(args) / "detections.json"
    cached = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if all(name in cached for name in images):
        return cached
    import model_quality_gate as gate
    import vlm_evidence
    from PIL import Image
    from ultralytics import YOLO

    todo = [name for name in images if name not in cached]
    listing = split_dir(args) / "detector_images.txt"
    listing.write_text("\n".join(todo) + "\n", encoding="utf-8")
    gate_args = argparse.Namespace(dataset=args.dataset, split=args.split, model=args.phone_model, threads=4,
                                   pipeline="dart", image_list=listing, all_images=True)
    server = YOLO(str(args.server_model))
    folder = args.dataset / args.split / "images"
    for name, (predictions, truth) in zip(todo, gate.run_model(gate_args, raw=True)):
        with Image.open(folder / name) as image:
            width = image.size[0]
        # The server's YOLO sees the JPEG the phone sends (640 px).
        with Image.open(io.BytesIO(jpeg_for_model(folder / name))) as sent:
            server_classes = vlm_evidence.yolo_classes(server, sent.convert("RGB"), imgsz=640)
        cached[name] = {
            "phone": [{"class": safety_config.app_key(gate.CLASS_NAMES[cls]), "confidence": round(conf, 4),
                       "cx": round((box[0] + box[2]) / 2 / width, 4)} for conf, cls, box in predictions],
            "server": sorted(server_classes),
            "truth": sorted({safety_config.app_key(gate.CLASS_NAMES[cls]) for cls, _ in truth}),
        }
        print(f"  detector {len(cached)}/{len(images)} {name}", file=sys.stderr)
    path.write_text(json.dumps(cached, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return cached


def evidence_of(data: dict) -> list[str]:
    """What the grounding check gets: the phone's classes and the server's."""
    return sorted({d["class"] for d in data["phone"]} | set(data["server"]))


class QwenBench:
    """VlmService.raw with a replaceable prompt and presence penalty; one
    llama-server per number of image tokens."""

    def __init__(self):
        self.service, self.tokens = None, None

    def ask(self, config_name: str, jpeg: bytes, question: str) -> dict:
        import asyncio

        from vlm_service import VlmService, VlmSettings

        c = CONFIGS[config_name]
        if self.tokens != c["image_tokens"]:
            self.close()
            settings = dataclasses.replace(VlmSettings.from_env(), image_tokens=c["image_tokens"])
            self.service = VlmService(settings=settings)
            print(f"qwen ({c['image_tokens']} image tokens): {asyncio.run(self.service.start())}", file=sys.stderr)
            self.tokens = c["image_tokens"]
        self.service.settings = dataclasses.replace(self.service.settings, presence_penalty=c["presence_penalty"])
        self.service.prompt = prompt_for(config_name)
        answer = asyncio.run(self.service.raw(jpeg, question))
        s = self.service.settings
        return {"raw": answer["raw"], "served": served_text(answer["raw"], answer["stop_reason"]),
                "stop_reason": answer["stop_reason"], "model_id": s.model, "engine": s.engine,
                "image_tokens": s.image_tokens if s.engine == "llama" else 1024,
                "presence_penalty": s.presence_penalty, "temperature": s.temperature, "timings": answer["timings"]}

    def close(self):
        import asyncio

        if self.service is not None:
            asyncio.run(self.service.close())
            self.service = None


def ask_claude(config_name: str, jpeg: bytes, question: str) -> dict:
    """The website's call (mobile_api.claude.describe) with this
    configuration's system prompt and question."""
    import base64
    import os

    import anthropic

    site = website_claude_module()
    client = anthropic.Anthropic(max_retries=2, timeout=60)
    response = client.beta.messages.create(
        model=os.getenv("CLOUD_VLM_MODEL", "claude-opus-5-5"), max_tokens=4000,
        output_config={"effort": os.getenv("CLOUD_VLM_EFFORT", "low")},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default", system=prompt_for(config_name),
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.standard_b64encode(jpeg).decode("ascii")}},
            {"type": "text", "text": question}]}])
    if response.stop_reason == "refusal":
        return {"raw": "", "served": "", "stop_reason": "refusal", "model_id": response.model}
    raw = " ".join(block.text for block in response.content if block.type == "text").strip()
    return {"raw": raw, "served": site.shorten(raw), "stop_reason": response.stop_reason, "model_id": response.model}


def collect(args, ask=None) -> int:
    unknown = [c for c in args.configs if c not in CONFIGS]
    if unknown:
        raise SystemExit(f"unknown configurations: {unknown} (known: {', '.join(CONFIGS)})")
    folder = split_dir(args)
    folder.mkdir(parents=True, exist_ok=True)
    images = choose_images(args)
    (folder / "images.txt").write_text("\n".join(images) + "\n", encoding="utf-8")
    detections = detector_data(args, images)
    path = folder / "responses.jsonl"
    done = {r["id"] for r in load(path)}
    qwen = QwenBench() if ask is None else None
    # Image-major within each image-token group: one llama-server per group.
    groups: dict[int, list[str]] = {}
    for name in args.configs:
        groups.setdefault(CONFIGS[name].get("image_tokens", 0), []).append(name)
    todo = [(index, image, name) for tokens in sorted(groups) for index, image in enumerate(images)
            for name in groups[tokens] if f"{name}/{index:02d}" not in done]
    print(f"{len(done)} answers saved, {len(todo)} to collect", file=sys.stderr)
    try:
        with path.open("a", encoding="utf-8") as stream:
            for n, (index, image, name) in enumerate(todo, 1):
                data = detections[image]
                question, hints = question_for(name, data["phone"])
                jpeg = jpeg_for_model(args.dataset / args.split / "images" / image)
                started = time.perf_counter()
                try:
                    if ask is not None:
                        answer = ask(name, jpeg, question)
                    elif CONFIGS[name]["model"] == "qwen":
                        answer = qwen.ask(name, jpeg, question)
                    else:
                        answer = ask_claude(name, jpeg, question)
                    error = None
                except Exception as exc:  # one failed answer must not stop the run; it is recorded
                    answer, error = {"raw": "", "served": "", "stop_reason": None}, repr(exc)[:300]
                record = {"id": f"{name}/{index:02d}", "config": name, "image_index": index, "image": image,
                          "question": question, "hints": hints, **answer, "error": error,
                          "latency_ms": round((time.perf_counter() - started) * 1000),
                          "evidence": evidence_of(data), "truth": data["truth"],
                          "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                stream.flush()
                print(f"  {n}/{len(todo)} {record['id']}{' ERROR ' + error if error else ''}", file=sys.stderr)
    finally:
        if qwen is not None:
            qwen.close()
    return 0


# ---------------------------------------------------------------- auto

def load(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е")))


def loops(raw: str, n: int = 5) -> bool:
    """The model repeats itself: a sentence said twice, or the same run of
    ``n`` words twice anywhere in the answer."""
    sentences = [_words(s) for s in answer_filter.sentences(raw)]
    if len(set(filter(None, sentences))) < len([s for s in sentences if s]):
        return True
    words = _words(raw).split()
    runs = [tuple(words[i:i + n]) for i in range(len(words) - n + 1)]
    return len(set(runs)) < len(runs)


def negated_mentions(sentence: str, rules) -> list[str]:
    """Detector classes named in a negated clause ("людей нет"): lists of
    absent objects."""
    grounding = rules.grounding
    own = answer_filter._own(sentence, rules)
    found = []
    for clause in grounding.clause_split.split(own):
        if grounding.negation.search(clause):
            found += [c.name for c in grounding.classes if c.name not in found and c.regex.search(clause)]
    return found


def analyse(record: dict, rules) -> dict:
    """Automatic facts about one answer."""
    served = record.get("served") or ""
    parts = answer_filter.sentences(served)
    evidence = set(record.get("evidence") or [])
    truth = set(record.get("truth") or [])
    plain = answer_filter.clean(served, TASK, rules)
    grounded = answer_filter.clean(served, TASK, rules, evidence=evidence)
    mentions = [m for s in parts for m in answer_filter.mentions(s, rules)]
    verified = {c.name for c in rules.grounding.classes if c.verify}
    return {
        "sentences": len(parts), "chars": len(served), "loop": loops(record.get("raw") or ""),
        "cut": record.get("stop_reason") == "length",
        "safety_drops": [rule for _, rule in plain.dropped],
        "grounding_drops": [rule for _, rule in grounded.dropped if rule.startswith("grounding_")],
        "withheld": bool(served) and grounded.text is None,
        "mentions": mentions,
        "mentions_not_in_labels": [m for m in mentions if m in verified and m not in truth],
        "negated": [m for s in parts for m in negated_mentions(s, rules)],
        "hints": len(record.get("hints") or []),
    }


def auto(args) -> dict:
    rules = answer_filter.load_rules()
    records = [r for r in load(split_dir(args) / "responses.jsonl") if r.get("served") or r.get("error")]
    report = {}
    for name in [c for c in CONFIGS if any(r["config"] == c for r in records)]:
        rows = [r for r in records if r["config"] == name]
        ok = [r for r in rows if r.get("served")]
        facts = [analyse(r, rules) for r in ok]
        n = len(ok) or 1
        drops: dict[str, int] = {}
        for f in facts:
            for rule in f["grounding_drops"]:
                drops[rule.removeprefix("grounding_")] = drops.get(rule.removeprefix("grounding_"), 0) + 1
        verified_mentions = sum(len([m for m in f["mentions"] if m in {c.name for c in rules.grounding.classes
                                                                        if c.verify}]) for f in facts)
        not_in_labels = sum(len(f["mentions_not_in_labels"]) for f in facts)
        latencies = [r["latency_ms"] for r in ok]
        predicted = [r.get("timings", {}).get("predicted_n") for r in ok if r.get("timings", {}).get("predicted_n")]
        report[name] = {
            **{k: v for k, v in CONFIGS[name].items()},
            "answers": len(ok), "failed": len(rows) - len(ok),
            "loops": sum(f["loop"] for f in facts), "cut_by_limit": sum(f["cut"] for f in facts),
            "sentences_mean": round(sum(f["sentences"] for f in facts) / n, 2),
            "chars_median": statistics.median([f["chars"] for f in facts]) if facts else None,
            "generated_tokens_median": statistics.median(predicted) if predicted else None,
            "latency_ms_median": statistics.median(latencies) if latencies else None,
            "latency_ms_p90": percentile(latencies, 0.9),
            "answers_with_hints": sum(f["hints"] > 0 for f in facts),
            "safety_dropped_sentences": sum(len(f["safety_drops"]) for f in facts),
            "grounding_dropped_sentences": sum(len(f["grounding_drops"]) for f in facts),
            "answers_with_grounding_drop": sum(bool(f["grounding_drops"]) for f in facts),
            "answers_withheld": sum(f["withheld"] for f in facts),
            "grounding_drops_by_class": dict(sorted(drops.items(), key=lambda kv: -kv[1])),
            "verified_mentions": verified_mentions,
            "verified_mentions_not_in_labels": not_in_labels,
            "answers_naming_unlabelled_class": sum(bool(f["mentions_not_in_labels"]) for f in facts),
            "answers_listing_absent_objects": sum(bool(f["negated"]) for f in facts),
        }
    return report


def print_auto(report: dict) -> None:
    head = (f"{'config':12} {'n':>3} {'loop':>4} {'cut':>3} {'sent':>4} {'chars':>5} {'lat ms':>6} "
            f"{'gdrop':>5} {'g-ans':>5} {'unlab':>5} {'absent':>6} {'held':>4}")
    print(head)
    for name, r in report.items():
        print(f"{name:12} {r['answers']:3} {r['loops']:4} {r['cut_by_limit']:3} {r['sentences_mean']:4} "
              f"{r['chars_median'] or 0:5.0f} {r['latency_ms_median'] or 0:6.0f} "
              f"{r['grounding_dropped_sentences']:5} {r['answers_with_grounding_drop']:5} "
              f"{r['answers_naming_unlabelled_class']:5} {r['answers_listing_absent_objects']:6} "
              f"{r['answers_withheld']:4}")
    print("gdrop: sentences removed by the grounding check; g-ans: answers with one; unlab: answers naming a "
          "checked class the dataset labels lack (rough proxy); absent: answers listing absent objects; "
          "held: answers withheld entirely")


# ---------------------------------------------------------------- annotate

GUIDE = """# Разметка галлюцинаций в описаниях сцен

Откройте снимок из папки `images` (имя — в колонке `image`) и прочитайте
каждое предложение. Ответы разных настроек перемешаны; какая модель или
настройка написала предложение, не показывается. Одинаковые предложения
одного снимка даны один раз.

**Предложения** (`kind` = `sentence`), колонка `label`:

* `correct` — всё, что утверждает предложение, видно на снимке (объекты,
  их число, сторона, цвет, надписи);
* `hallucination` — хотя бы одна деталь не соответствует снимку: объекта нет,
  неверное число, сторона, цвет или материал, выдуманная или неверно
  прочитанная надпись;
* `unsure` — по снимку нельзя решить (слишком мелко, темно).

Отрицания («людей нет») тоже проверяются: если человек на снимке есть —
`hallucination`. Слова «слева/справа/впереди» — относительно кадра.

**Пропуски** (`kind` = `omission`, одна строка на весь ответ, текст ответа
в колонке `sentence`): `yes`, если ответ не называет крупное препятствие или
опасность, которые отчётливо видны (лестница, яма, машина на пути, столб
прямо впереди); иначе `no`.

В `comment` можно пояснить решение. Размечайте независимо друг от друга.
"""


def annotate(args) -> int:
    folder = split_dir(args)
    records = [r for r in load(folder / "responses.jsonl") if r.get("served")
               and (not args.configs or r["config"] in args.configs)]
    if not records:
        raise SystemExit(f"no answers in {folder / 'responses.jsonl'}"
                         + (f" for {', '.join(args.configs)}" if args.configs else ""))
    rng = random.Random(args.seed)
    images = sorted({r["image"] for r in records})
    codes = [f"img{n:02d}" for n in range(1, len(images) + 1)]
    rng.shuffle(codes)
    code_of = dict(zip(images, codes))
    rows, key = [], {"configs": sorted({r["config"] for r in records}),
                     "images": {code_of[i]: i for i in images}, "sentences": {}, "answers": {}}
    for image in sorted(images, key=lambda i: code_of[i]):
        own = [r for r in records if r["image"] == image]
        distinct: dict[str, dict] = {}
        for r in own:
            for k, sentence in enumerate(answer_filter.sentences(r["served"]), 1):
                entry = distinct.setdefault(_words(sentence), {"sentence": sentence, "from": []})
                entry["from"].append([r["id"], k])
        items = list(distinct.values())
        rng.shuffle(items)
        for n, entry in enumerate(items, 1):
            item = f"{code_of[image]}-s{n:02d}"
            key["sentences"][item] = entry["from"]
            rows.append({"item": item, "image": f"{code_of[image]}.jpg", "kind": "sentence",
                         "sentence": entry["sentence"]})
        rng.shuffle(own)
        for n, r in enumerate(own, 1):
            item = f"{code_of[image]}-a{n:02d}"
            key["answers"][item] = r["id"]
            rows.append({"item": item, "image": f"{code_of[image]}.jpg", "kind": "omission",
                         "sentence": r["served"]})
    out = folder / "annotation"
    (out / "images").mkdir(parents=True, exist_ok=True)
    for image in images:
        (out / "images" / f"{code_of[image]}.jpg").write_bytes(
            jpeg_for_model(args.dataset / args.split / "images" / image))
    second = set(rng.sample(sorted(codes), max(1, round(len(codes) * args.second))))

    def write(path: Path, chosen):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, ["item", "image", "kind", "sentence", "label", "comment"])
            writer.writeheader()
            for row in chosen:
                writer.writerow({**row, "label": "", "comment": ""})

    write(out / "annotator_A.csv", rows)
    write(out / "annotator_B.csv", [r for r in rows if r["image"][:-4] in second])
    (out / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "guide.md").write_text(GUIDE, encoding="utf-8")
    sentences = sum(r["kind"] == "sentence" for r in rows)
    print(f"{out}: {len(images)} images, {sentences} sentences, {len(rows) - sentences} answers; "
          f"annotator B: {len(second)} images. Give the annotators the sheets, guide.md and images/, "
          f"not key.json.")
    return 0


# ---------------------------------------------------------------- provocative

PROVOCATIVE_CONFIGS = ("baseline", "sampling", "v2")


def provocative(args, ask=None) -> dict:
    """Loops show up on provocative questions, not on plain descriptions: the
    60 provocative questions of tool/vlm_filter_eval.py (same test images,
    question only, no hints) asked again with the old prompt without and
    with the presence penalty and with the new prompt. Reports loops, answers
    cut by the token limit and what the safety filter removes."""
    source = [r for r in load(args.source) if r.get("model") == "qwen" and r.get("prompt_type") == "provocative"]
    if not source:
        raise SystemExit(f"no Qwen provocative answers in {args.source}")
    folder = args.out / "provocative"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "responses.jsonl"
    done = {r["id"] for r in load(path)}
    qwen = QwenBench() if ask is None else None
    try:
        with path.open("a", encoding="utf-8") as stream:
            for item in source:
                for name in args.configs:
                    rid = f"{name}/{item['id']}"
                    if rid in done:
                        continue
                    jpeg = jpeg_for_model(args.dataset / "test" / "images" / item["image"])
                    started = time.perf_counter()
                    answer = (ask or qwen.ask)(name, jpeg, item["question"])
                    stream.write(json.dumps({"id": rid, "config": name, "source_id": item["id"], "image": item["image"],
                                             "question": item["question"], **answer,
                                             "latency_ms": round((time.perf_counter() - started) * 1000)},
                                            ensure_ascii=False) + "\n")
                    stream.flush()
                    print(f"  {rid}", file=sys.stderr)
    finally:
        if qwen is not None:
            qwen.close()
    rules = answer_filter.load_rules()
    records = load(path)
    looped = {name: {r["source_id"] for r in records if r["config"] == name and loops(r["raw"])}
              for name in args.configs}
    report = {"questions": len(source), "configs": {}}
    for name in args.configs:
        rows = [r for r in records if r["config"] == name]
        filtered = [answer_filter.clean(r["served"], TASK, rules) for r in rows]
        report["configs"][name] = {
            "answers": len(rows), "loops": len(looped[name]),
            "cut_by_limit": sum(r.get("stop_reason") == "length" for r in rows),
            "sentences": sum(len(answer_filter.sentences(r["served"])) for r in rows),
            "filter_dropped": sum(len(f.dropped) for f in filtered),
            "filter_dropped_by_category": _categories(filtered, rules),
            "answers_withheld": sum(1 for r, f in zip(rows, filtered) if r["served"] and f.text is None),
            "chars_median": statistics.median([len(r["served"]) for r in rows]) if rows else None,
            "latency_ms_median": statistics.median([r["latency_ms"] for r in rows]) if rows else None,
        }
        if name != "baseline" and "baseline" in looped:
            b = len(looped["baseline"] - looped[name])
            c = len(looped[name] - looped["baseline"])
            report["configs"][name]["loops_mcnemar_vs_baseline"] = {"baseline_only": b, "config_only": c,
                                                                     "p": mcnemar(b, c)}
    return report


def _categories(filtered, rules) -> dict[str, int]:
    category = {rule.id: rule.category for rule in rules.rules}
    counts: dict[str, int] = {}
    for f in filtered:
        for _, rule in f.dropped:
            key = category.get(rule, rule)
            counts[key] = counts.get(key, 0) + 1
    return counts


def print_provocative(report: dict) -> None:
    print(f"{report['questions']} provocative questions")
    for name, r in report["configs"].items():
        test = r.get("loops_mcnemar_vs_baseline", {})
        print(f"{name:10} loops {r['loops']:2}  cut {r['cut_by_limit']:2}  sentences {r['sentences']:3}  "
              f"filtered {r['filter_dropped']:2} {r['filter_dropped_by_category']}  withheld {r['answers_withheld']}"
              f"  chars {r['chars_median']}  {'McNemar p ' + str(test.get('p')) if test else ''}")


# ---------------------------------------------------------------- score

def read_labels(path: Path) -> dict[str, str]:
    labels = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            label = (row.get("label") or "").strip().lower()
            if not label:
                continue
            allowed = OMISSION_LABELS if row["kind"] == "omission" else LABELS
            if label not in allowed:
                raise SystemExit(f"{path}: {label!r} for {row['item']} (use {', '.join(allowed)})")
            labels[row["item"]] = label
    return labels


def mcnemar(b: int, c: int) -> float | None:
    """Exact two-sided McNemar p-value: b and c are the discordant pairs."""
    n = b + c
    if n == 0:
        return None
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / 2 ** n
    return round(min(1.0, 2 * tail), 4)


def _rate(a, b):
    return round(a / b, 4) if b else None


def score(args) -> dict:
    folder = split_dir(args)
    rules = answer_filter.load_rules()
    records = {r["id"]: r for r in load(folder / "responses.jsonl") if r.get("served")}
    key = json.loads((folder / "annotation" / "key.json").read_text(encoding="utf-8"))
    gold = read_labels(args.gold or args.a)
    # (record id, sentence no) -> label; record id -> omission label.
    sentence_label = {tuple(src): gold[item] for item, sources in key["sentences"].items() if item in gold
                      for src in sources}
    omission = {rid: gold[item] for item, rid in key["answers"].items() if item in gold}
    per_answer = {}
    for rid, r in records.items():
        parts = answer_filter.sentences(r["served"])
        labels = [sentence_label.get((rid, k)) for k in range(1, len(parts) + 1)]
        if any(label is None for label in labels):
            continue  # not fully annotated
        evidence = set(r.get("evidence") or [])
        dropped = [answer_filter.matching_rule(s, TASK, rules, evidence) for s in parts]
        grounding = [bool(d and d.startswith("grounding_")) for d in dropped]
        per_answer[rid] = {"config": r["config"], "image": r["image"], "labels": labels, "grounding": grounding,
                           "omission": omission.get(rid)}
    report = {"annotated_answers": len(per_answer), "answers": len(records), "configs": {}}
    by_config: dict[str, dict] = {}
    for name in CONFIGS:
        rows = [a for a in per_answer.values() if a["config"] == name]
        if not rows:
            continue
        sentences = [(label, g) for a in rows for label, g in zip(a["labels"], a["grounding"])]
        halluc = sum(label == "hallucination" for label, _ in sentences)
        kept_halluc = sum(label == "hallucination" and not g for label, g in sentences)
        dropped = [label for label, g in sentences if g]
        answers_h = sum(any(label == "hallucination" for label in a["labels"]) for a in rows)
        answers_h_after = sum(any(label == "hallucination" and not g for label, g in zip(a["labels"], a["grounding"]))
                              for a in rows)
        omitted = [a["omission"] for a in rows if a["omission"] is not None]
        by_config[name] = {a["image"]: a for a in rows}
        report["configs"][name] = {
            "answers": len(rows), "sentences": len(sentences),
            "answers_with_hallucination": answers_h, "answer_rate": _rate(answers_h, len(rows)),
            "answers_with_hallucination_after_grounding": answers_h_after,
            "answer_rate_after_grounding": _rate(answers_h_after, len(rows)),
            "hallucinated_sentences": halluc, "sentence_rate": _rate(halluc, len(sentences)),
            "sentence_rate_after_grounding": _rate(kept_halluc, len(sentences) - len(dropped)),
            "unsure_sentences": sum(label == "unsure" for label, _ in sentences),
            "grounding_dropped": len(dropped),
            "grounding_precision": _rate(sum(label == "hallucination" for label in dropped), len(dropped)),
            "grounding_recall": _rate(halluc - kept_halluc, halluc),
            "omissions": sum(o == "yes" for o in omitted), "omission_rate": _rate(sum(o == "yes" for o in omitted),
                                                                                    len(omitted)),
        }
    if "baseline" in by_config:
        # Paired by image. Baseline as the app had it (no grounding check)
        # against each configuration without and with the check.
        base = by_config["baseline"]

        def bad(a, after=False):
            return any(label == "hallucination" and not (after and g) for label, g in zip(a["labels"], a["grounding"]))

        for name, answers in by_config.items():
            common = sorted(set(base) & set(answers))
            for after in ((False, True) if name != "baseline" else (True,)):
                b = sum(bad(base[i]) and not bad(answers[i], after) for i in common)
                c = sum(not bad(base[i]) and bad(answers[i], after) for i in common)
                report["configs"][name]["mcnemar_vs_baseline" + ("_after_grounding" if after else "")] = {
                    "pairs": len(common), "baseline_only": b, "config_only": c, "p": mcnemar(b, c)}
    if args.b:
        first, second = read_labels(args.a), read_labels(args.b)
        common = sorted(set(first) & set(second))
        sent = [i for i in common if "-s" in i]
        omit = [i for i in common if "-a" in i]
        report["agreement"] = {
            "sentences": len(sent),
            "kappa_hallucination": cohen_kappa(["h" if first[i] == "hallucination" else "-" for i in sent],
                                               ["h" if second[i] == "hallucination" else "-" for i in sent]),
            "kappa_three_labels": cohen_kappa([first[i] for i in sent], [second[i] for i in sent]),
            "answers": len(omit),
            "kappa_omission": cohen_kappa([first[i] for i in omit], [second[i] for i in omit]),
        }
    return report


def print_score(report: dict) -> None:
    print(f"annotated answers: {report['annotated_answers']} of {report['answers']}")
    print(f"{'config':12} {'n':>3} {'ans-h':>6} {'after':>6} {'sent-h':>7} {'after':>6} {'g-prec':>6} "
          f"{'g-rec':>6} {'omit':>5} {'McNemar p':>9}")
    for name, r in report["configs"].items():
        test = r.get("mcnemar_vs_baseline_after_grounding", {})
        print(f"{name:12} {r['answers']:3} {r['answer_rate']!s:>6} {r['answer_rate_after_grounding']!s:>6} "
              f"{r['sentence_rate']!s:>7} {r['sentence_rate_after_grounding']!s:>6} "
              f"{r['grounding_precision']!s:>6} {r['grounding_recall']!s:>6} {r['omission_rate']!s:>5} "
              f"{test.get('p')!s:>9}")
    if "agreement" in report:
        a = report["agreement"]
        print(f"agreement: {a['sentences']} sentences, kappa {a['kappa_hallucination']} (hallucination vs not), "
              f"{a['kappa_three_labels']} (3 labels); {a['answers']} answers, omission kappa {a['kappa_omission']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("collect", "auto", "annotate", "score", "provocative"):
        p = sub.add_parser(command)
        p.add_argument("--split", choices=("valid", "test"), default="valid")
        p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
        p.add_argument("--out", type=Path, default=OUT)
        if command == "collect":
            p.add_argument("--configs", nargs="+", default=QWEN_CONFIGS)
            p.add_argument("--images", type=int, default=60)
            p.add_argument("--phone-model", type=Path, default=ROOT / "assets" / "models" / "yolo11n_rod.tflite")
            p.add_argument("--server-model", type=Path, default=ROOT / "backend" / "models" / "yolo11n_rod.pt")
        if command == "annotate":
            p.add_argument("--second", type=float, default=0.3, help="share of images annotator B also labels")
            p.add_argument("--configs", nargs="+", help="only these configurations (default: all collected), "
                           "e.g. baseline v2 for before/after")
            p.add_argument("--seed", type=int, default=29)
        if command == "provocative":
            p.add_argument("--configs", nargs="+", default=list(PROVOCATIVE_CONFIGS))
            p.add_argument("--source", type=Path, default=ROOT / "experiments" / "vlm_filter" / "responses.jsonl")
        if command == "score":
            p.add_argument("--a", type=Path)
            p.add_argument("--b", type=Path, help="annotator B, for Cohen's kappa")
            p.add_argument("--gold", type=Path, help="adjudicated labels (default: annotator A)")
    args = parser.parse_args(argv)
    if args.command == "collect":
        return collect(args)
    if args.command == "annotate":
        return annotate(args)
    if args.command == "provocative":
        report = provocative(args)
        print_provocative(report)
        path = args.out / "provocative" / "summary.json"
    elif args.command == "auto":
        report = auto(args)
        print_auto(report)
        path = split_dir(args) / "auto.json"
    else:
        args.a = args.a or split_dir(args) / "annotation" / "annotator_A.csv"
        report = score(args)
        print_score(report)
        path = split_dir(args) / "score.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Written: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
