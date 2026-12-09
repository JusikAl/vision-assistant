"""Time to the first spoken sentence and to the full answer of the local
Qwen3-VL, through the backend's own VlmService (docs/sist2027_experiments.md,
section 6). Frames are prepared like the phone's: 640 px, JPEG q78.

    .venv\\Scripts\\python tool/vlm_stream_bench.py --engine llama --out llama.json
    .venv\\Scripts\\python tool/vlm_stream_bench.py --engine ollama --out ollama.json

--engine llama starts llama-server itself (and stops it at the end); --engine
ollama needs a running Ollama. Prints per-image times and the medians; --out
keeps every answer for a side-by-side read.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from PIL import Image  # noqa: E402
from vlm_service import VlmService, VlmSettings  # noqa: E402

ROD_VALID = (Path.home() / ".cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset/versions/4"
             / "ROD-Dataset/dataset/valid/images")
# The app's describe question (VlmTask.describe in lib/services/vlm_service.dart).
QUESTION = "Кратко опиши, что видно на снимке."
# Section 6 of docs/sist2027_experiments.md (December 2026) was measured with
# the earlier question, prompt and sampling:
#   --question "Опиши видимое окружение на русском языке в 2–4 предложениях."
#   --prompt tool/vlm_prompts/qwen_v1.txt --presence-penalty 0


def phone_jpeg(path: Path) -> bytes:
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((640, 640))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=78)
        return out.getvalue()


async def run(args) -> list[dict]:
    images = sorted(p for p in args.images.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    images = images[::args.step][:args.count]
    settings = VlmSettings(engine=args.engine, image_tokens=args.image_tokens,
                           presence_penalty=args.presence_penalty)
    prompt = args.prompt.read_text(encoding="utf-8") if args.prompt else None
    service = VlmService(settings=settings, prompt=prompt)
    print("start:", await service.start(), flush=True)
    print("warm-up:", await service.warm_up(), flush=True)
    rows = []
    try:
        for i, path in enumerate(images):
            image = phone_jpeg(path)
            started = time.perf_counter()
            events = await service.stream(image=image, question=args.question, request_id=f"bench-{i}",
                                          captured_at=datetime.now(timezone.utc), owner="127.0.0.1")
            first, sentences, last = None, [], {}
            async for event in events:
                if event["type"] == "sentence":
                    first = first or (time.perf_counter() - started) * 1000
                    sentences.append(event["text"])
                else:
                    last = event
            total = (time.perf_counter() - started) * 1000
            rows.append({"image": path.name, "first_sentence_ms": first, "total_ms": total, "sentences": sentences,
                         "result": last.get("type"), "timings": last.get("timings"),
                         "server_filter_rules": last.get("server_filter_rules")})
            tokens = (last.get("timings") or {}).get("prompt_tokens")
            print(f"{path.name}: first sentence {first and round(first)} ms, full {round(total)} ms, "
                  f"{len(sentences)} sentences, {tokens} prompt tokens", flush=True)
    finally:
        await service.close()
    answered = [row for row in rows if row["first_sentence_ms"]]
    if answered:
        median = {key: round(statistics.median(row[key] for row in answered))
                  for key in ("first_sentence_ms", "total_ms")}
        print(f"{args.engine}: first sentence {median['first_sentence_ms']} ms, full answer "
              f"{median['total_ms']} ms (medians, {len(answered)}/{len(rows)} answered)")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--engine", choices=("llama", "ollama"), default="llama")
    parser.add_argument("--image-tokens", type=int, default=256, help="llama-server minimum per image")
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--prompt", type=Path, help="system prompt file (default: the backend's)")
    parser.add_argument("--presence-penalty", type=float, default=VlmSettings.presence_penalty)
    parser.add_argument("--images", type=Path, default=ROD_VALID)
    parser.add_argument("--step", type=int, default=120, help="every N-th image, sorted by name")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--out", type=Path, help="JSON with every answer")
    args = parser.parse_args(argv)
    rows = asyncio.run(run(args))
    if args.out:
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
