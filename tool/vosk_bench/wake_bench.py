"""Offline "Эй, Нави" (openWakeWord) benchmark on PC: cost per hop, detection.

Python port of OpenWakeWordEngine.process (same three ONNX models from
assets/models/openwakeword, 1 intra-op thread, 1280-sample hops, 480-sample
overlap, mel/10+2, 76x32 mel window, 16x96 features, threshold 0.88 with a
19-hop cooldown, 30 warm-up hops of silence).

What it measures:
  * inference time per 80 ms hop on this PC -> the CPU share the audio
    thread needs in real time (phone cores are slower; the share scales);
  * detections on synthetic Irina "Эй, Нави" clips (a proxy voice: the model
    was trained for real speakers, so a miss here is not a field miss rate),
    with and without lost audio (AudioRecord overrun model, as in
    vosk_bench.py), and false activations on non-wake speech.
"""
import csv
import json
import statistics
import time
import wave
from pathlib import Path

import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "assets/models/openwakeword"
AUDIO = ROOT / "build/vosk_bench/audio"
THRESHOLD = 0.88


class Engine:
    def __init__(self):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.sessions = [ort.InferenceSession(str(MODELS / n), options, providers=["CPUExecutionProvider"])
                         for n in ("melspectrogram.onnx", "embedding_model.onnx", "hey_navi.onnx")]
        self.names = [s.get_inputs()[0].name for s in self.sessions]
        self.reset()

    def reset(self):
        self.raw = np.zeros(1760, np.float32)
        self.overlap = False
        self.mel = np.ones((76, 32), np.float32)
        self.features = np.zeros((16, 96), np.float32)
        self.cooldown = 0
        for _ in range(30):
            self.process(np.zeros(1280, np.int16), suppress=True)

    def process(self, pcm, suppress=False):
        overlap = 480 if self.overlap else 0
        self.raw[overlap:overlap + 1280] = pcm.astype(np.float32)
        audio = self.raw[:1280 + overlap][None, :]
        mel = self.sessions[0].run(None, {self.names[0]: audio})[0].reshape(-1, 32) / 10 + 2
        self.mel = np.concatenate([self.mel[mel.shape[0]:], mel])
        self.raw[:480] = self.raw[overlap + 800:overlap + 1280]
        self.overlap = True
        emb = self.sessions[1].run(None, {self.names[1]: self.mel[None, :, :, None]})[0].reshape(96)
        self.features = np.concatenate([self.features[1:], emb[None, :]])
        score = float(self.sessions[2].run(None, {self.names[2]: self.features[None]})[0].reshape(-1)[0])
        if self.cooldown > 0:
            self.cooldown -= 1
            return score, False
        if suppress or score < THRESHOLD:
            return score, False
        self.cooldown = 19
        return score, True


def read(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)


def lose(x, ms, rng):
    if ms <= 0:
        return x
    voiced = np.nonzero(np.abs(x) > 200)[0]
    n = int(ms * 16)
    start = int(rng.integers(voiced[0], max(voiced[0] + 1, voiced[-1] - n // 2)))
    return np.concatenate([x[:start], x[start + n:]])


def detect(engine, x, rng, hop_times):
    engine.reset()
    pcm = np.concatenate([rng.normal(0, 30, 8000), x, rng.normal(0, 30, 16000)])
    pcm = np.clip(pcm, -32768, 32767).astype(np.int16)
    peak, hits = 0.0, 0
    for i in range(0, pcm.size - 1279, 1280):
        started = time.perf_counter()
        score, hit = engine.process(pcm[i:i + 1280])
        hop_times.append((time.perf_counter() - started) * 1000)
        peak, hits = max(peak, score), hits + hit
    return peak, hits


def main():
    rows = list(csv.DictReader(open(AUDIO / "manifest.csv", encoding="utf-8")))
    wake = [r for r in rows if r["kind"] == "wake"]
    other = [r for r in rows if r["kind"] in ("command", "negative")]
    engine = Engine()
    rng = np.random.default_rng(3)
    hop_times, report = [], {"threshold": THRESHOLD, "voice": "Microsoft Irina Desktop (synthetic)"}
    for lost in (0, 200, 600):
        results = [detect(engine, lose(read(AUDIO / r["file"]), lost, rng), rng, hop_times) for r in wake]
        report[f"wake_lost_{lost}ms"] = {
            "clips": len(results),
            "detected": sum(h > 0 for _, h in results),
            "peak_score_median": round(statistics.median(p for p, _ in results), 3),
        }
    false = [detect(engine, read(AUDIO / r["file"]), rng, hop_times) for r in other]
    report["non_wake_speech"] = {"clips": len(false), "false_activations": sum(h for _, h in false),
                                 "peak_score_max": round(max(p for p, _ in false), 3)}
    hop_times.sort()
    report["hop_ms_pc"] = {"median": round(statistics.median(hop_times), 3),
                           "p95": round(hop_times[int(0.95 * len(hop_times))], 3), "hops": len(hop_times)}
    report["cpu_share_of_one_core_pc_pct"] = round(100 * statistics.median(hop_times) / 80, 2)
    out = ROOT / "tool/vosk_bench/results/wake_bench.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
