"""Offline Vosk command benchmark (PC, no network, no phone).

Runs the app's own model (android/app/src/main/assets/vosk-model-small-ru-0.22)
with the app's grammar, N-best = 3 and the native streaming loop of
VoskBridge.recognize (200 ms blocks, incomplete-phrase guard, merge of final
segments), then routes the result exactly like VoiceCommandRouter.

Input: synthetic speech from synthesize.ps1 (Windows "Irina", ru-RU). It is a
proxy for real voices: absolute accuracy on people will differ; the numbers
compare CONFIGURATIONS (router rule, audio loss, pauses, noise) on identical
audio.

Limits, stated in the report:
  * desktop libvosk 0.3.45 has no vosk_recognizer_set_endpointer_delays, so
    the app's 0.9 s end-of-speech delay cannot be reproduced; endpoints here
    are the library defaults. Latency is reported as decoder compute time
    (real-time factor) on this PC, not as phone end-to-end latency;
  * "audio loss" models an AudioRecord overrun: a thread stall of S ms with a
    capture buffer of B ms loses max(0, S - B) ms of audio.

Usage:  python tool/vosk_bench/vosk_bench.py [--audio build/vosk_bench/audio]
"""
import argparse
import csv
import json
import os
import random
import statistics
import time
import wave
from pathlib import Path

import numpy as np

os.environ.setdefault("VOSK_LOG_LEVEL", "-1")
import vosk  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "android/app/src/main/assets/vosk-model-small-ru-0.22"
RATE = 16000
BLOCK = 6400  # bytes = 200 ms, as in VoskBridge

# VoskBridge.PHRASES / REJECTIONS (grammar v2-context-guards).
PHRASES = ["начать", "начни", "запусти", "закончить", "останови", "стоп",
           "остановить", "остановись", "остановитесь", "стой", "хватит", "повтори", "помощь",
           "что впереди", "что передо мной", "опиши окружение", "опиши обстановку",
           "что вокруг", "[unk]"]
REJECTIONS = ["не", "нет", "как", "почему", "когда", "надо", "нужно", "можно",
              "это", "я", "мы", "ты", "вы", "он", "она", "они", "не начинай", "не начинать",
              "не останавливай", "не останавливать", "не надо", "как начать", "как остановить"]
GRAMMAR = PHRASES + REJECTIONS
COMMAND_PHRASES = [p for p in PHRASES if p != "[unk]"]

# VoiceCommandRouter.phrases
ROUTES = {"начать": "start", "начни": "start", "запусти": "start", "закончить": "stop",
          "останови": "stop", "стоп": "stop",
          "остановить": "stop", "остановись": "stop", "остановитесь": "stop",
          "стой": "stop", "хватит": "stop", "повтори": "repeat", "помощь": "help",
          "что впереди": "describe",
          "что передо мной": "describe", "опиши окружение": "describeEnvironment",
          "опиши обстановку": "describeEnvironment", "что вокруг": "describe"}


def normalize(text):
    import re
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^а-яa-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def route_strict(primary, alternatives):
    """VoiceCommandRouter.route before this change."""
    command = ROUTES.get(normalize(primary))
    if command is None:
        return None, "primary_unknown"
    if any(ROUTES.get(normalize(a)) != command for a in alternatives):
        return None, "alternatives_conflict"
    return command, None


def route_actions(primary, alternatives):
    """Changed rule: only an alternative naming a DIFFERENT ACTION vetoes.

    Alternatives that are [unk], empty, a rejection phrase or a partial word
    are what N-best always lists for a clean command; they say nothing
    against it. A competing command (e.g. 'начать' vs 'останови') still
    rejects, so an ambiguous start/stop is never executed.
    """
    command = ROUTES.get(normalize(primary))
    if command is None:
        return None, "primary_unknown"
    for a in alternatives:
        other = ROUTES.get(normalize(a))
        if other is not None and other != command:
            return None, "alternatives_conflict"
    return command, None


def best(raw):
    value = json.loads(raw)
    alts = value.get("alternatives")
    return alts[0] if alts else value


def merge(segments):
    """VoskFinals.merge without the wake pre-roll (no shared audio here)."""
    parts = [best(s) for s in segments]
    text = " ".join(p.get("text", "").strip() for p in parts if p.get("text", "").strip())
    alternatives = []
    for index, raw in enumerate(segments):
        for alt in json.loads(raw).get("alternatives", []):
            chosen = list(parts)
            chosen[index] = alt
            combined = " ".join(p.get("text", "").strip() for p in chosen if p.get("text", "").strip())
            if combined not in alternatives:
                alternatives.append(combined)
    return text, alternatives


def read_wav(path):
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)


def trim(x, threshold=200):
    voiced = np.nonzero(np.abs(x) > threshold)[0]
    return x[voiced[0]:voiced[-1] + 1] if voiced.size else x


def add_noise(x, snr_db, rng):
    if snr_db is None:
        return x
    noise = np.cumsum(rng.normal(0, 1, x.size))  # brown noise, street-like rumble
    noise -= np.convolve(noise, np.ones(400) / 400, mode="same")
    noise += rng.normal(0, 0.5, x.size)  # plus some broadband hiss
    speech = trim(x)
    p_s = np.mean(speech ** 2) if speech.size else 1.0
    p_n = np.mean(noise ** 2)
    return x + noise * np.sqrt(p_s / (p_n * 10 ** (snr_db / 10)))


def to_pcm(x):
    return np.clip(x, -32768, 32767).astype(np.int16).tobytes()


def recognize(model, pcm):
    """VoskBridge.recognize: stream 200 ms blocks, stop at a complete final."""
    rec = vosk.KaldiRecognizer(model, RATE, json.dumps(GRAMMAR, ensure_ascii=False))
    rec.SetWords(True)
    rec.SetMaxAlternatives(3)
    segments, compute, stop_ms, reason = [], 0.0, None, "audio_end"
    for offset in range(0, len(pcm), BLOCK):
        block = pcm[offset:offset + BLOCK]
        started = time.perf_counter()
        endpoint = rec.AcceptWaveform(block)
        if endpoint:
            raw = rec.Result()
        compute += time.perf_counter() - started
        if endpoint:
            segments.append(raw)
            text, _ = merge(segments)
            incomplete = bool(text) and any(p.startswith(text + " ") for p in PHRASES)
            if text and not incomplete:
                stop_ms, reason = (offset + len(block)) / 32.0, "endpoint"
                break
    started = time.perf_counter()
    segments.append(rec.FinalResult())
    compute += time.perf_counter() - started
    text, alternatives = merge(segments)
    return {"text": text, "alternatives": alternatives, "stop_ms": stop_ms,
            "reason": reason, "compute_ms": compute * 1000}


def wer(ref, hyp):
    r, h = ref.split(), hyp.split()
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)], max(1, len(r))


def lose_audio(x, lost_ms, rng):
    """Remove lost_ms of samples inside the speech, as an overrun does."""
    if lost_ms <= 0:
        return x
    voiced = np.nonzero(np.abs(x) > 200)[0]
    if voiced.size == 0:
        return x
    n = int(lost_ms * RATE / 1000)
    start = int(rng.integers(voiced[0], max(voiced[0] + 1, voiced[-1] - n // 2)))
    return np.concatenate([x[:start], x[start + n:]])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", default=str(ROOT / "build/vosk_bench/audio"))
    parser.add_argument("--out", default=str(ROOT / "tool/vosk_bench/results"))
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    audio = Path(args.audio)
    rows = list(csv.DictReader(open(audio / "manifest.csv", encoding="utf-8")))
    clips = [r for r in rows if r["kind"] in ("command", "negative")]
    model = vosk.Model(str(MODEL))
    rng = np.random.default_rng(args.seed)
    silence = lambda s: rng.normal(0, 30, int(s * RATE))  # quiet room floor

    def run(name, items):
        results = []
        for ref, kind, x in items:
            out = recognize(model, to_pcm(x))
            out.update(ref=ref, kind=kind, audio_ms=x.size / 16.0)
            for rule, fn in (("strict", route_strict), ("actions", route_actions)):
                out[f"route_{rule}"], out[f"reject_{rule}"] = fn(out["text"], out["alternatives"])
            results.append(out)
        return summarize(name, results), results

    def summarize(name, results):
        cmds = [r for r in results if r["kind"] == "command"]
        negs = [r for r in results if r["kind"] == "negative"]
        errors = words = 0
        for r in cmds:
            e, n = wer(r["ref"], r["text"])
            errors, words = errors + e, words + n
        s = {"condition": name, "commands": len(cmds), "negatives": len(negs),
             "wer_pct": round(100 * errors / max(1, words), 1),
             "primary_text_correct_pct": round(100 * sum(r["text"] == r["ref"] for r in cmds) / max(1, len(cmds)), 1)}
        for rule in ("strict", "actions"):
            ok = sum(r[f"route_{rule}"] == ROUTES[r["ref"]] for r in cmds)
            wrong = sum(r[f"route_{rule}"] not in (None, ROUTES[r["ref"]]) for r in cmds)
            conflict = sum(r[f"reject_{rule}"] == "alternatives_conflict" for r in cmds)
            false_action = sum(r[f"route_{rule}"] is not None for r in negs)
            s[rule] = {"command_accuracy_pct": round(100 * ok / max(1, len(cmds)), 1),
                       "missed_pct": round(100 * (len(cmds) - ok - wrong) / max(1, len(cmds)), 1),
                       "wrong_action_pct": round(100 * wrong / max(1, len(cmds)), 1),
                       "rejected_by_alternatives": conflict,
                       "false_action_on_negatives_pct": round(100 * false_action / max(1, len(negs)), 1)}
        rtf = [r["compute_ms"] / r["audio_ms"] for r in results]
        s["decoder_compute_ms_median"] = round(statistics.median(r["compute_ms"] for r in results), 1)
        s["real_time_factor_median"] = round(statistics.median(rtf), 4)
        return s

    base = []
    for r in clips:
        x = trim(read_wav(audio / r["file"]))
        base.append((r["text"], r["kind"], x))

    def framed(x, snr=None):
        return add_noise(np.concatenate([silence(0.4), x, silence(1.6)]), snr, rng)

    summaries, details = [], {}
    for snr in (None, 20, 10, 5):
        name = "clean" if snr is None else f"noise_snr_{snr}db"
        s, d = run(name, [(t, k, framed(x, snr)) for t, k, x in base])
        summaries.append(s); details[name] = d
    # AudioRecord overrun: stall S ms, capture buffer B ms -> lost max(0, S-B).
    for buffer_ms, label in ((200, "old_buffer_200ms"), (2000, "new_buffer_2000ms")):
        for stall in (400, 800):
            lost = max(0, stall - buffer_ms)
            name = f"{label}_stall_{stall}ms_lost_{lost}ms"
            items = [(t, k, framed(lose_audio(x, lost, rng))) for t, k, x in base]
            s, d = run(name, items)
            s["lost_audio_ms"] = lost
            summaries.append(s); details[name] = d
    # Pause inside a two-word command must not cut the phrase.
    words = {}
    for r in rows:
        if r["kind"].startswith("word:"):
            words.setdefault(r["kind"][5:], []).append(trim(read_wav(audio / r["file"])))
    for pause in (0.3, 0.6, 0.9):
        items = [(text, "command", framed(np.concatenate([parts[0], silence(pause), *parts[1:]])))
                 for text, parts in words.items()]
        s, d = run(f"pause_{int(pause * 1000)}ms_inside_phrase", items)
        summaries.append(s); details[s["condition"]] = d

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "vosk_bench.json").write_text(json.dumps(
        {"model": MODEL.name, "grammar_size": len(GRAMMAR), "block_ms": 200, "n_best": 3,
         "voice": "Microsoft Irina Desktop (synthetic)", "summaries": summaries,
         "details": details}, ensure_ascii=False, indent=1), "utf-8")
    for s in summaries:
        print(json.dumps(s, ensure_ascii=False))


if __name__ == "__main__":
    main()
