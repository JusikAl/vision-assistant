"""Cold/warm measurements of the existing FastAPI/Ollama path, same JPEG."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import httpx

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:8000')
parser.add_argument('--trials', type=int, default=4)
args = parser.parse_args()
manifest = json.loads(Path('docs/qwen3_vl_quality_manifest.json').read_text(encoding='utf-8'))
source = manifest[0]
jpeg = Path(source['path']).read_bytes()
rows = []
with httpx.Client(timeout=60, trust_env=False) as client:
    for trial in range(args.trials):
        started = time.perf_counter()
        response = client.post(args.url + '/vlm/describe', data={
            'request_id': f'tz10-{time.time_ns()}',
            'question': 'Опиши видимое окружение на русском языке в 2–4 предложениях.',
            'captured_at': datetime.now(timezone.utc).isoformat(),
        }, files={'image': ('frame.jpg', jpeg, 'image/jpeg')})
        row = {'trial': trial, 'http_status': response.status_code,
               'client_http_ms': (time.perf_counter() - started) * 1000,
               'response': response.json()}
        rows.append(row)
        Path('docs/tz10_vlm_benchmark.json').write_text(json.dumps({
            'source_image_sha256': source['sha256'], 'same_image_each_trial': True,
            'rows': rows, 'cold_definition': 'Inspect measured Ollama load_ms; process first request is separate',
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(row, ensure_ascii=False), flush=True)
