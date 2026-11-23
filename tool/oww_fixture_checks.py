"""Score the SAPI fixtures without changing the model or selected threshold."""
import hashlib
import json
from pathlib import Path
import wave
import numpy as np
from oww_reference import reference

directory = Path('.codex-tmp/tz10/synthetic-fixtures')
rows = []
for path in sorted(directory.glob('*.wav')):
    with wave.open(str(path)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        data = bytes(16000) + audio.readframes(audio.getnframes()) + bytes(64000)
    pcm = np.frombuffer(data, dtype='<i2').copy()
    expected = path.stem == 'positive'
    result = reference(pcm)
    maximum = max(result['scores'])
    rows.append({'fixture': path.stem, 'expected_activation': expected,
                 'activated': maximum >= .88, 'peak_score': maximum,
                 'passed': (maximum >= .88) == expected,
                 'pcm_sha256': hashlib.sha256(data).hexdigest(), 'audio_ms': len(data)/32})
output = {'synthetic': True, 'voice': 'Microsoft Irina Desktop', 'threshold': .88,
          'not_live_acceptance': True, 'rows': rows}
Path('docs/oww_synthetic_checks.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
print(json.dumps(output, indent=2))
