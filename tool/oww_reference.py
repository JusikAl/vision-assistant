"""Check supplied baseline-v2 hashes and compare Android with OWW 0.6.0.

python tool/oww_reference.py --write .codex-tmp/tz10/input.pcm
python tool/oww_reference.py --compare .codex-tmp/tz10/android-replay.json
Synthetic PCM only; this does not measure wake-phrase accuracy.
"""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from openwakeword.utils import AudioFeatures

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "assets/models/openwakeword"


def fixture():
    random = np.random.default_rng(20261122)
    noise = random.integers(-4096, 4096, 1280 * 40, dtype=np.int16)
    time = np.arange(1280 * 20) / 16000
    tones = (8000 * np.sin(2 * np.pi * 317 * time) +
             3000 * np.sin(2 * np.pi * 1031 * time)).astype(np.int16)
    return np.concatenate([np.zeros(1280 * 5, dtype=np.int16), noise, tones,
                           np.zeros(1280 * 5, dtype=np.int16)]).astype('<i2')


def reference(pcm):
    assert importlib.metadata.version("openwakeword") == "0.6.0"
    config = json.loads((MODELS / "config.json").read_text())
    hashes = {**config["frontend_sha256"], "hey_navi.onnx": config["model_sha256"]}
    for filename, expected in hashes.items():
        assert hashlib.sha256((MODELS / filename).read_bytes()).hexdigest() == expected, filename
    frontend = AudioFeatures(melspec_model_path=str(MODELS / "melspectrogram.onnx"),
                             embedding_model_path=str(MODELS / "embedding_model.onnx"),
                             inference_framework="onnx", ncpu=1)
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    model = ort.InferenceSession(str(MODELS / "hey_navi.onnx"), options,
                                providers=["CPUExecutionProvider"])
    for _ in range(30):
        frontend(np.zeros(1280, dtype=np.int16))
        model.run(None, {"embeddings": frontend.get_features(16)})
    scores, embeddings, mels = [], [], []
    for offset in range(0, len(pcm) - 1279, 1280):
        frontend(pcm[offset:offset+1280])
        scores.append(float(model.run(None, {"embeddings": frontend.get_features(16)})[0][0, 0]))
        embeddings.append(frontend.feature_buffer[-1].tolist())
        mels.append(frontend.melspectrogram_buffer[-8:].flatten().tolist())
    return {"scores": scores, "embeddings": embeddings, "mels": mels,
            "sha256": hashes, "input_sha256": hashlib.sha256(pcm.tobytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', type=Path)
    parser.add_argument('--compare', type=Path)
    parser.add_argument('--pcm', type=Path, help='Optional PCM16 LE mono 16000 Hz engineering fixture')
    parser.add_argument('--output', type=Path, default=ROOT / 'docs/oww_frontend_parity.json')
    args = parser.parse_args()
    pcm = np.frombuffer(args.pcm.read_bytes(), dtype='<i2').copy() if args.pcm else fixture()
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_bytes(pcm.tobytes())
    expected = reference(pcm)
    if args.compare:
        actual = json.loads(args.compare.read_text(encoding='utf-8'))
        summary = {k: expected[k] for k in ('sha256', 'input_sha256')}
        summary.update(hops=len(expected['scores']), warmup_hops=30,
                       openwakeword=importlib.metadata.version('openwakeword'),
                       python_onnxruntime=ort.__version__, synthetic=True)
        passed = True
        for key, tolerance in [('mels', .001), ('embeddings', .001), ('scores', .0001)]:
            a, b = np.asarray(actual[key]), np.asarray(expected[key])
            assert a.shape == b.shape, (key, a.shape, b.shape)
            error = float(np.max(np.abs(a-b)))
            summary[key] = {'max_absolute_error': error, 'tolerance': tolerance,
                            'passed': error <= tolerance}
            passed &= error <= tolerance
        summary['android_chunk_sizes'] = actual['chunk_sizes']
        hits, cooldown = [], 0
        for index, score in enumerate(expected['scores']):
            if cooldown:
                cooldown -= 1
            elif score >= .88:
                hits.append(index)
                cooldown = 19
        summary['activations_match'] = actual['activations'] == hits
        passed &= summary['activations_match']
        summary['passed'] = bool(passed)
        args.output.write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print(json.dumps(summary, indent=2))
        assert passed, 'Frontend parity failed'
    else:
        print(json.dumps({'hashes_verified': True, 'hops': len(expected['scores']),
                          'max_score': max(expected['scores'], default=0),
                          'input_sha256': expected['input_sha256']}))


if __name__ == '__main__':
    main()
