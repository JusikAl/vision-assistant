"""qwen3.5:2b against the current qwen3-vl:2b-instruct on the 50 photos of
../human50: the same images, detector hints, prompt, sampling, image tokens,
filter rules and llama-server binary. Only the model files differ, and the
chat template where Qwen3.5 needs its own (thinking switched off).

The backend and the app are not changed. Each model gets its own llama-server
(one at a time: the GPU has 4 GB), one unrecorded request first, then one
request per photo. The peak GPU memory is sampled while it answers.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/qwen35/run.py [--models old new] [--limit 3]

Writes <model>.json (answers) and <model>_run.json (speed, memory, server).
"""
import argparse
import asyncio
import dataclasses
import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402
import vlm_answer_filter as answer_filter  # noqa: E402
import llama_runner  # noqa: E402
from vlm_service import VlmService, VlmSettings  # noqa: E402

MODELS = {'old': 'qwen3-vl:2b-instruct', 'new': 'qwen3.5:2b'}
# What replaces "--no-jinja --chat-template chatml" of llama_runner.command.
TEMPLATE = {'old': None, 'new': ['--jinja', '--reasoning', 'off']}
PORT = 11437
CONFIG = 'v2'  # the server's current settings
HUMAN50 = HERE.parent / 'human50'
plain_command = llama_runner.command


class GpuPeak(threading.Thread):
    """Highest memory.used (MiB) of the GPU while it runs."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.first, self.done = 0, None, threading.Event()

    @staticmethod
    def used():
        out = subprocess.run(['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True).stdout
        return int(out.split()[0])

    def run(self):
        while not self.done.is_set():
            value = self.used()
            self.first = value if self.first is None else self.first
            self.peak = max(self.peak, value)
            self.done.wait(0.3)


def percentile(values, q):
    values = sorted(values)
    return round(values[min(len(values) - 1, round(q * (len(values) - 1)))])


async def run(key, limit):
    model = MODELS[key]
    files = llama_runner.find_files(model)
    if files is None:
        raise SystemExit(f'{model}: not pulled')

    def command(*args, **kwargs):
        line = plain_command(*args, **kwargs)
        if TEMPLATE[key]:
            at = line.index('--no-jinja')
            line[at:at + 3] = TEMPLATE[key]
        return line
    llama_runner.command = command

    c = bench.CONFIGS[CONFIG]
    settings = dataclasses.replace(VlmSettings(), engine='llama', llama_url=f'http://127.0.0.1:{PORT}',
                                   image_tokens=c['image_tokens'], presence_penalty=c['presence_penalty'])
    log = HERE / f'{key}_llama-server.log'
    log.unlink(missing_ok=True)
    server = llama_runner.LlamaServer(files, settings.llama_url, num_ctx=settings.num_ctx,
                                      image_tokens=settings.image_tokens, log_path=log)
    gpu = GpuPeak()
    gpu.start()
    started = await server.start()
    print(model, started, file=sys.stderr)
    if started['status'] != 'started':
        raise SystemExit('llama-server did not start')
    arguments = [Path(x).name if '\\' in x else x for x in server.process.args]
    service = VlmService(settings=settings, prompt=bench.prompt_for(CONFIG))
    detections = json.loads((HUMAN50 / 'out/valid/detections.json').read_text(encoding='utf-8'))
    images = (HUMAN50 / 'out/valid/images.txt').read_text(encoding='utf-8').split()[:limit]
    rules = answer_filter.load_rules()
    folder = bench.DEFAULT_DATASET / 'valid' / 'images'
    rows = []
    try:
        for n, image in enumerate([images[0], *images]):  # n == 0: warm-up
            data = detections[image]
            question, hints = bench.question_for(CONFIG, data['phone'])
            jpeg = bench.jpeg_for_model(folder / image)
            begin = time.perf_counter()
            try:
                answer, error = await service.raw(jpeg, question), None
            except Exception as exc:  # recorded; the run goes on
                answer, error = {'raw': '', 'stop_reason': None, 'timings': {}}, repr(exc)[:300]
            ms = round((time.perf_counter() - begin) * 1000)
            if n == 0:
                continue
            served = bench.served_text(answer['raw'], answer['stop_reason'])
            evidence = bench.evidence_of(data)
            g = answer_filter.clean(served or '', bench.TASK, rules, evidence=set(evidence))
            rows.append({'n': n, 'image': image, 'hints': hints, 'evidence': evidence, 'truth': data['truth'],
                         'raw': answer['raw'], 'kept': g.kept, 'dropped': g.dropped,
                         'spoken': answer_filter.spoken(g, bench.TASK, rules), 'error': error,
                         'stop_reason': answer['stop_reason'], 'latency_ms': ms, 'timings': answer['timings']})
            print(f"{key} {n}/{len(images)} {ms} ms", file=sys.stderr)
    finally:
        gpu.done.set()
        gpu.join()
        await server.stop()
    (HERE / f'{key}.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    latency = [r['latency_ms'] for r in rows if not r['error']]
    part = lambda name: [r['timings'].get(name) or 0 for r in rows if not r['error']]  # noqa: E731
    summary = {'model': model, 'date': time.strftime('%Y-%m-%d %H:%M'), 'server': started,
               'command': arguments,
               'answers': len(rows), 'errors': sum(bool(r['error']) for r in rows),
               'latency_ms': {'median': round(statistics.median(latency)), 'p90': percentile(latency, .9),
                              'max': max(latency)} if latency else None,
               'prompt_ms_median': round(statistics.median(part('prompt_eval_ms'))) if latency else None,
               'answer_ms_median': round(statistics.median(part('eval_ms'))) if latency else None,
               'prompt_tokens_median': statistics.median(part('prompt_tokens')) if latency else None,
               'answer_tokens_median': statistics.median(part('eval_tokens')) if latency else None,
               'gpu_mib': {'before': gpu.first, 'peak': gpu.peak}}
    (HERE / f'{key}_run.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', nargs='+', choices=MODELS, default=list(MODELS))
    parser.add_argument('--limit', type=int, default=50)
    options = parser.parse_args()
    for name in options.models:
        asyncio.run(run(name, options.limit))
