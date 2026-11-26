"""Exercise the real laptop endpoints only. Never contacts an Android device."""
import argparse
import json
import secrets
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--lan-ip', required=True)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--output', default='docs/tz14_local_validation.json')
    args = parser.parse_args()
    results = {'scope': 'laptop localhost and own LAN interface; no Android/ADB',
               'lan_ip': args.lan_ip, 'port': args.port, 'checks': {}}
    with httpx.Client(timeout=55, trust_env=False) as client:
        tags = client.get('http://127.0.0.1:11434/api/tags')
        results['checks']['ollama_tags'] = {'http': tags.status_code,
            'models': [m['name'] for m in tags.json()['models']]}
        for host in ('127.0.0.1', args.lan_ip):
            started = time.perf_counter()
            health = client.get(f'http://{host}:{args.port}/health')
            results['checks'][f'health_{host}'] = {'http': health.status_code,
                'elapsed_ms': round((time.perf_counter() - started) * 1000, 2), 'json': health.json()}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind((args.lan_ip, 0))
            udp.settimeout(3)
            nonce = secrets.token_hex(16)
            udp.sendto(f'NAVI_VLM_DISCOVER {nonce}'.encode(), (args.lan_ip, 8001))
            data, source = udp.recvfrom(512)
            reply = json.loads(data)
            assert reply['nonce'] == nonce and reply['port'] == args.port
            results['checks']['discovery'] = {'source': source, 'json': reply}
        fields = {'request_id': 'tz14-local-' + secrets.token_hex(6),
                  'question': 'Опиши видимое окружение на русском языке в 2–4 предложениях.',
                  'captured_at': datetime.now(timezone.utc).isoformat()}
        started = time.perf_counter()
        with Path('backend/test.jpg').open('rb') as image:
            description = client.post(f'http://{args.lan_ip}:{args.port}/vlm/describe',
                data=fields, files={'image': ('frame.jpg', image, 'image/jpeg')})
        results['checks']['describe'] = {'http': description.status_code,
            'elapsed_ms': round((time.perf_counter() - started) * 1000, 2), 'json': description.json()}
        cancel = client.delete(f'http://127.0.0.1:{args.port}/vlm/requests/{fields["request_id"]}')
        results['checks']['cancel_completed_request'] = {'http': cancel.status_code, 'json': cancel.json()}
    Path(args.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(results, ensure_ascii=True, indent=2))
    return 0 if description.status_code == 200 else 1


if __name__ == '__main__':
    raise SystemExit(main())
