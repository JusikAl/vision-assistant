"""Local Qwen3-VL client: llama-server (started by llama_runner from Ollama's
files) or Ollama itself. No model, camera or image files are owned here.

The model's answer is streamed and cut into sentences as they complete; every
finished sentence is filtered at once and, for a client that accepts
application/x-ndjson, sent on immediately, so the phone speaks the first
sentence while the model still writes the rest."""
import asyncio
import base64
import contextlib
import io
import ipaddress
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError

import llama_runner
import pairing
import vlm_answer_filter

PROMPT = (Path(__file__).parent / "prompts" / "scene_description.txt").read_text(encoding="utf-8")
UNAVAILABLE = "Подробное описание сейчас недоступно"
ENGINES = ("ollama", "llama")
# A kept sentence must hold Russian words; read and bus answers may be a bare number.
LANGUAGE = {"describe": re.compile("[а-яА-ЯёЁ]"), "read": re.compile("[а-яА-ЯёЁ0-9]"),
            "bus": re.compile("[а-яА-ЯёЁ0-9]")}
logger = logging.getLogger("uvicorn.error")


def ollama_keep_alive(value: str) -> int | str:
    """Ollama reads a bare number as seconds (-1: keep loaded for good) but
    rejects digits sent as a string ("-1": "missing unit in duration", HTTP
    400), so digits go out as a JSON number and durations ("10m") as text."""
    value = value.strip()
    return int(value) if re.fullmatch(r"-?\d+", value) else value


def _loopback(url: str) -> bool:
    address = urlparse(url)
    return (address.scheme == "http" and address.hostname in ("localhost", "127.0.0.1", "::1")
            and not address.username and not address.password)


@dataclass(frozen=True)
class VlmSettings:
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-vl:2b-instruct"
    # "llama": llama-server at llama_url, started from Ollama's binary and
    # model files with image_tokens as the per-image minimum (Ollama forces
    # 1024); "ollama": Ollama's own /api/chat.
    engine: str = "ollama"
    llama_url: str = "http://127.0.0.1:11435"
    image_tokens: int = 256
    timeout_seconds: float = 45
    max_image_bytes: int = 768 * 1024
    max_pixels: int = 4_194_304
    max_dimension: int = 768
    max_description: int = 600
    num_ctx: int = 2048
    num_predict: int = 160
    temperature: float = 0.15
    # Qwen recommends presence_penalty 1.5 for its VL instruct models; without
    # it (llama-server's default is 0) the 2B model loops on a phrase until
    # the token limit ("Слева видна дверь, справа лестница…" four times), and
    # the loops are where invented objects pile up.
    presence_penalty: float = 1.5
    allowed_networks: str = "127.0.0.0/8,::1/128"
    pairing_code: str = ""  # see pairing.py; empty = loopback clients only
    # Ollama keep_alive: -1 keeps Qwen loaded for as long as Ollama runs, so
    # no request after an idle pause pays the ~28 s cold load again.
    keep_alive: str = "-1"

    def __post_init__(self):
        if not _loopback(self.ollama_url) or not _loopback(self.llama_url):
            raise ValueError("The model server must use a local loopback HTTP endpoint")
        if self.engine not in ENGINES:
            raise ValueError(f"VLM engine must be one of {ENGINES}")
        if self.model != "qwen3-vl:2b-instruct":
            raise ValueError("TZ8 requires the measured local qwen3-vl:2b-instruct model")
        if not 1 <= self.timeout_seconds <= 180 or not 1 <= self.max_image_bytes <= 768 * 1024:
            raise ValueError("Invalid VLM resource limits")
        if not 128 <= self.max_dimension <= 768 or not 1 <= self.num_predict <= 160 or not 64 <= self.image_tokens <= 2048:
            raise ValueError("Invalid VLM image/token limits")
        if not 0 <= self.temperature <= 1.5 or not 0 <= self.presence_penalty <= 2:
            raise ValueError("Invalid VLM sampling settings")
        if self.pairing_code and pairing.normalize(self.pairing_code) != self.pairing_code:
            raise ValueError("Invalid pairing code")

    @classmethod
    def from_env(cls):
        engine = os.getenv("VLM_ENGINE", "auto").strip().lower()
        if engine == "auto":
            # llama-server whenever Ollama's binary and the pulled model are found.
            engine = "llama" if llama_runner.find_files(cls.model) else "ollama"
        return cls(ollama_url=os.getenv("OLLAMA_BASE_URL", cls.ollama_url),
                   engine=engine,
                   llama_url=os.getenv("VLM_LLAMA_URL", cls.llama_url),
                   image_tokens=int(os.getenv("VLM_IMAGE_TOKENS", str(cls.image_tokens))),
                   timeout_seconds=float(os.getenv("VLM_TIMEOUT_SECONDS", "45")),
                   max_dimension=int(os.getenv("VLM_MAX_DIMENSION", "768")),
                   num_ctx=int(os.getenv("VLM_NUM_CTX", "2048")),
                   num_predict=int(os.getenv("VLM_NUM_PREDICT", "160")),
                   temperature=float(os.getenv("VLM_TEMPERATURE", str(cls.temperature))),
                   presence_penalty=float(os.getenv("VLM_PRESENCE_PENALTY", str(cls.presence_penalty))),
                   allowed_networks=os.getenv("VLM_ALLOWED_NETWORKS", cls.allowed_networks),
                   pairing_code=pairing.from_env() or "",
                   keep_alive=os.getenv("VLM_KEEP_ALIVE", cls.keep_alive))


def prepare_jpeg(data: bytes, settings: VlmSettings) -> tuple[bytes, tuple[int, int]]:
    if not data or len(data) > settings.max_image_bytes:
        raise HTTPException(413 if data else 400, "JPEG size limit exceeded" if data else "Empty JPEG")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "JPEG" or image.width * image.height > settings.max_pixels:
                raise ValueError("Expected a bounded JPEG")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((settings.max_dimension, settings.max_dimension))
            output = io.BytesIO()
            image.save(output, "JPEG", quality=85)
            return output.getvalue(), image.size
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(400, "Invalid JPEG") from error


class SpokenAnswer:
    """The answer as it will be spoken, built one finished sentence at a time.

    Defense in depth, not a factual correctness guarantee: the phone applies
    the same rules (assets/config/vlm_filter_rules.json) before speech. An
    unsafe sentence is dropped whole, never reworded; a description starts
    with the code-added "На снимке"; sentences past `limit` characters are not
    added, nor those past the rules' sentence limit for the task (counted
    over the model's sentences, kept or dropped)."""

    def __init__(self, task: str, limit: int, evidence: set[str] | None = None):
        self.task, self.limit = task, limit
        # Detector classes on the frame (None: no detector data, not checked).
        self.evidence = evidence
        self.kept: list[str] = []
        self.dropped: list[str] = []  # rule id of every dropped sentence
        self.full = False  # the character limit was reached
        self.max_sentences = vlm_answer_filter.load_rules().sentence_limit(task)
        self.seen = 0  # the model's sentences handed to add()

    @property
    def closed(self) -> bool:
        """No later sentence can be spoken: the model may be stopped."""
        return self.full or (self.max_sentences is not None and self.seen >= self.max_sentences)

    def add(self, sentence: str) -> str | None:
        """The sentence as it is spoken, or None when it is dropped."""
        if self.full:
            return None
        self.seen += 1
        if self.max_sentences is not None and self.seen > self.max_sentences:
            self.dropped.append(vlm_answer_filter.SENTENCE_LIMIT)
            return None
        filtered = vlm_answer_filter.clean(sentence, self.task, evidence=self.evidence)
        self.dropped += [rule for _, rule in filtered.dropped]
        if filtered.text is None:
            return None
        if not LANGUAGE[self.task].search(filtered.text):
            self.dropped.append("no_russian_text")
            return None
        text = filtered.text if self.kept else vlm_answer_filter.spoken(filtered, self.task)
        if len(" ".join([*self.kept, text])) > self.limit:
            self.full = True
            return None
        self.kept.append(text)
        return text

    def text(self) -> str:
        """The whole spoken answer; 503 when no sentence was kept."""
        if not self.kept:
            unsafe = self.dropped and "no_russian_text" not in self.dropped
            raise HTTPException(503, "Model returned navigation advice" if unsafe
                                else "Model returned an invalid description")
        return " ".join(self.kept)


def checked_description(text: str, limit: int, task: str = "describe") -> str:
    """A whole answer through SpokenAnswer (non-streaming callers and tests)."""
    answer = SpokenAnswer(task, limit)
    for sentence in vlm_answer_filter.sentences(text):
        answer.add(sentence)
    return answer.text()


def _ollama_chunk(line: str, stats: dict) -> str | None:
    if not line.strip():
        return None
    chunk = json.loads(line)
    if chunk.get("done") is True:
        stats["done_reason"] = chunk.get("done_reason") or "stop"
        stats["timings"] = {
            **{key.removesuffix("_duration") + "_ms": round(chunk.get(key, 0) / 1e6, 2)
               for key in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration")},
            "prompt_tokens": chunk.get("prompt_eval_count"), "eval_tokens": chunk.get("eval_count")}
    return (chunk.get("message") or {}).get("content")


def _llama_chunk(line: str, stats: dict) -> str | None:
    """One server-sent event of llama-server's OpenAI-compatible stream."""
    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
        return None
    chunk = json.loads(line[5:])
    choice = (chunk.get("choices") or [{}])[0]
    if choice.get("finish_reason"):
        stats["done_reason"] = choice["finish_reason"]
    timings = chunk.get("timings")
    if isinstance(timings, dict):
        stats["timings"] = {"prompt_eval_ms": timings.get("prompt_ms"), "eval_ms": timings.get("predicted_ms"),
                            "prompt_tokens": timings.get("prompt_n"), "eval_tokens": timings.get("predicted_n"),
                            "cached_tokens": timings.get("cache_n")}
    return (choice.get("delta") or {}).get("content")


class VlmService:
    def __init__(self, settings=None, transport=None, *, prompt: str | None = None, evidence=None):
        """``prompt``: another system prompt (tool/vlm_hallucination_bench.py
        compares versions). ``evidence``: ``async (jpeg) -> set[str] | None``,
        the detector classes on the frame (server.py runs its YOLO) for the
        grounding check of descriptions."""
        self.settings = settings or VlmSettings.from_env()
        self.transport = transport
        self.prompt = prompt or PROMPT
        self.evidence = evidence
        self.jobs = {}  # request_id -> (owning LAN address, task)
        self._lock = asyncio.Lock()
        self._completed_requests = 0
        self.runner: llama_runner.LlamaServer | None = None

    @property
    def _llama(self) -> bool:
        return self.settings.engine == "llama"

    @property
    def _chat_url(self) -> str:
        if self._llama:
            return self.settings.llama_url.rstrip("/") + "/v1/chat/completions"
        return self.settings.ollama_url.rstrip("/") + "/api/chat"

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=timeout, trust_env=False)

    def _payload(self, jpeg: bytes, question: str, *, max_tokens: int, stream: bool) -> dict:
        image = base64.b64encode(jpeg).decode("ascii")
        sampling = {"temperature": self.settings.temperature, "presence_penalty": self.settings.presence_penalty,
                    "seed": 7}
        if self._llama:
            return {"messages": [{"role": "system", "content": self.prompt},
                                 {"role": "user", "content": [
                                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
                                     {"type": "text", "text": question}]}],
                    "stream": stream, **sampling, "max_tokens": max_tokens}
        return {"model": self.settings.model, "stream": stream, "keep_alive": ollama_keep_alive(self.settings.keep_alive),
                "messages": [{"role": "system", "content": self.prompt},
                             {"role": "user", "content": question, "images": [image]}],
                "options": {**sampling, "num_ctx": self.settings.num_ctx, "num_predict": max_tokens}}

    async def start(self) -> dict:
        """Start llama-server when that engine is used. Never raises."""
        if not self._llama:
            return {"engine": "ollama"}
        self.runner = llama_runner.LlamaServer(
            llama_runner.find_files(self.settings.model), self.settings.llama_url,
            num_ctx=self.settings.num_ctx, image_tokens=self.settings.image_tokens, transport=self.transport)
        return {"engine": "llama", **await self.runner.start()}

    async def close(self):
        if self.runner is not None:
            await self.runner.stop()

    async def health(self):
        """Probe model availability only; never load a model or run inference."""
        available = False
        try:
            async with asyncio.timeout(2):
                async with self._client(2) as client:
                    if self._llama:
                        result = await client.get(self.settings.llama_url.rstrip("/") + "/health")
                        available = result.status_code == 200
                    else:
                        result = await client.get(self.settings.ollama_url.rstrip("/") + "/api/tags")
                        result.raise_for_status()
                        available = any(model.get("name") == self.settings.model or model.get("model") == self.settings.model
                                        for model in result.json().get("models", []))
        except (TimeoutError, httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
        return {"status": "ok", "vlm_available": available, "model": self.settings.model,
                "engine": self.settings.engine}

    async def _pieces(self, client, jpeg: bytes, question: str, stats: dict):
        """Text pieces of the answer as the model writes them. Sets
        stats["done_reason"] ("stop" or "length") once the model finishes, and
        stats["timings"] from the model server."""
        parse = _llama_chunk if self._llama else _ollama_chunk
        payload = self._payload(jpeg, question, max_tokens=self.settings.num_predict, stream=True)
        async with client.stream("POST", self._chat_url, json=payload) as response:
            if response.status_code != 200:
                raise HTTPException(503, UNAVAILABLE)
            async for line in response.aiter_lines():
                piece = parse(line, stats)
                if piece:
                    yield piece
                if "done_reason" in stats and not self._llama:
                    return

    async def _frame_evidence(self, jpeg: bytes, phone: set[str] | None) -> set[str] | None:
        """Detector classes on the frame: this server's YOLO (self.evidence)
        and what the phone saw. None when neither is available."""
        own = None
        if self.evidence is not None:
            try:
                async with asyncio.timeout(3):
                    own = await self.evidence(jpeg)
            except Exception as error:  # the description goes on without it
                logger.warning("VLM evidence failed: %s", type(error).__name__)
        if own is None and phone is None:
            return None
        return set(own or ()) | set(phone or ())

    async def _answer(self, image: bytes, question: str, task: str, emit, *,
                      phone_evidence: set[str] | None = None, evidence_out: asyncio.Future | None = None) -> dict:
        """Asks the model and hands every kept sentence to emit() as soon as
        it is finished. A description is checked against the detector classes
        on the frame (grounding) while the model writes; ``evidence_out`` gets
        them once known. Returns the result fields; raises HTTPException."""
        started = time.perf_counter()
        evidence_task = None
        try:
            async with asyncio.timeout(self.settings.timeout_seconds):
                prepared_at = time.perf_counter()
                jpeg, size = await asyncio.to_thread(prepare_jpeg, image, self.settings)
                preprocess_ms = (time.perf_counter() - prepared_at) * 1000
                if task == "describe":
                    evidence_task = asyncio.create_task(self._frame_evidence(jpeg, phone_evidence))
                    if evidence_out is not None:
                        # The start event waits for this, not for a sentence.
                        evidence_task.add_done_callback(
                            lambda done: evidence_out.done() or done.cancelled() or done.exception()
                            or evidence_out.set_result(done.result()))
                elif evidence_out is not None and not evidence_out.done():
                    evidence_out.set_result(None)  # nothing is checked: start at once
                answer = SpokenAnswer(task, self.settings.max_description)
                stats, text, finished, first_ms = {}, "", 0, None
                model_started = time.perf_counter()

                async def evidence_ready():
                    # Runs beside the model's prompt reading; awaited once,
                    # before the first sentence is checked.
                    nonlocal evidence_task
                    if evidence_task is not None:
                        answer.evidence = await evidence_task
                        evidence_task = None
                        if evidence_out is not None and not evidence_out.done():
                            evidence_out.set_result(answer.evidence)

                def take(sentences):
                    nonlocal first_ms
                    for sentence in sentences:
                        spoken = answer.add(sentence)
                        if spoken is not None:
                            first_ms = first_ms or (time.perf_counter() - model_started) * 1000
                            emit(spoken)

                async with self._client(self.settings.timeout_seconds) as client:
                    async with contextlib.aclosing(self._pieces(client, jpeg, question, stats)) as pieces:
                        async for piece in pieces:
                            text += piece
                            parts = vlm_answer_filter.sentences(text)
                            if len(parts) > finished + 1:
                                await evidence_ready()
                            take(parts[finished:-1])  # the last part may still grow
                            finished = max(finished, len(parts) - 1)
                            if answer.closed:
                                if not answer.full:  # a next sentence has begun
                                    answer.dropped.append(vlm_answer_filter.SENTENCE_LIMIT)
                                break  # closing the stream stops the generation
                model_ms = (time.perf_counter() - model_started) * 1000
                if not answer.closed:
                    if "done_reason" not in stats:
                        raise HTTPException(503, "Incomplete model response")
                    tail = vlm_answer_filter.sentences(text)[finished:]
                    if stats["done_reason"] == "length" and tail and tail[-1][-1] not in ".!?…":
                        tail = tail[:-1]  # cut mid-sentence by the token limit: not spoken
                        stats["cut_sentence"] = True
                    await evidence_ready()
                    take(tail)
                description = answer.text()
        except (TimeoutError, httpx.TimeoutException) as error:
            raise HTTPException(504, "VLM timeout") from error
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise HTTPException(503, UNAVAILABLE) from error
        finally:
            if evidence_task is not None:
                evidence_task.cancel()
            if evidence_out is not None and not evidence_out.done():
                evidence_out.set_result(answer.evidence if "answer" in locals() else None)
        # Model residency is measured separately (Ollama load_duration).
        first_request = self._completed_requests == 0
        self._completed_requests += 1
        return {"status": "success", "description": description, "model": self.settings.model,
                "engine": self.settings.engine, "first_completed_request": first_request,
                "model_http_ms": round(model_ms, 2),
                "first_sentence_ms": round(first_ms, 2) if first_ms is not None else None,
                "processing_ms": round((time.perf_counter() - started) * 1000, 2),
                "preprocessing_ms": round(preprocess_ms, 2), "image_width": size[0], "image_height": size[1],
                "done_reason": stats.get("done_reason"), "cut_sentence": stats.get("cut_sentence", False),
                "server_filter_rules": answer.dropped, "timings": stats.get("timings", {}),
                "evidence": sorted(answer.evidence) if answer.evidence is not None else None}

    async def raw(self, image: bytes, question: str) -> dict:
        """The model's answer before any filter, from the same request as
        describe(): engine, prompt, image preparation and token limit
        (tool/vlm_filter_eval.py evaluates the filter on these answers)."""
        jpeg, size = await asyncio.to_thread(prepare_jpeg, image, self.settings)
        stats, pieces = {}, []
        async with asyncio.timeout(self.settings.timeout_seconds):
            async with self._client(self.settings.timeout_seconds) as client:
                async with contextlib.aclosing(self._pieces(client, jpeg, question, stats)) as stream:
                    async for piece in stream:
                        pieces.append(piece)
        return {"raw": "".join(pieces), "stop_reason": stats.get("done_reason"), "timings": stats.get("timings", {}),
                "engine": self.settings.engine, "image_width": size[0], "image_height": size[1]}

    async def describe(self, *, image, question, request_id, captured_at, owner, task="describe", evidence=None):
        """The whole answer as one JSON result (clients without streaming).
        ``evidence``: detector classes the phone saw (None: not sent)."""
        if self._lock.locked():
            raise HTTPException(429, "VLM busy", headers={"Retry-After": "1"})
        async with self._lock:
            self.jobs[request_id] = (owner, asyncio.current_task())
            try:
                result = await self._answer(image, question, task, lambda _: None, phone_evidence=evidence)
                return {"request_id": request_id, "captured_at": captured_at.isoformat(), **result}
            finally:
                self.jobs.pop(request_id, None)

    async def stream(self, *, image, question, request_id, captured_at, owner, task="describe", evidence=None):
        """Reserves the model (429 when busy) and starts answering in a task of
        its own. Returns the events to send: start (with the detector classes
        the sentences are checked against), one per kept sentence as soon as
        it is written, then done or error."""
        if self._lock.locked():
            raise HTTPException(429, "VLM busy", headers={"Retry-After": "1"})
        await self._lock.acquire()  # free, so this does not suspend
        sentences: asyncio.Queue = asyncio.Queue()
        evidence_out = asyncio.get_running_loop().create_future()
        job = asyncio.create_task(self._answer(image, question, task, sentences.put_nowait,
                                               phone_evidence=evidence, evidence_out=evidence_out))
        self.jobs[request_id] = (owner, job)

        def finished(_):
            # A done callback runs even for a job cancelled before it started.
            if self.jobs.get(request_id, (None, None))[1] is job:
                del self.jobs[request_id]
            self._lock.release()
            if not job.cancelled():
                job.exception()  # retrieved here, so asyncio does not log it
            sentences.put_nowait(None)

        job.add_done_callback(finished)
        return self._events(job, sentences, request_id, captured_at, evidence_out)

    async def _events(self, job, sentences, request_id, captured_at, evidence_out):
        try:
            # The phone checks the sentences against the same classes (its
            # own and this server's YOLO), so both sides drop the same ones.
            await asyncio.wait({evidence_out, job}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
            evidence = evidence_out.result() if evidence_out.done() else None
            yield {"type": "start", "request_id": request_id, "captured_at": captured_at.isoformat(),
                   "model": self.settings.model, "engine": self.settings.engine,
                   "evidence": sorted(evidence) if evidence is not None else None}
            while (sentence := await sentences.get()) is not None:
                yield {"type": "sentence", "text": sentence}
            error = None if job.cancelled() else job.exception()
            if job.cancelled():
                yield {"type": "error", "status": 499, "detail": "Request cancelled"}
            elif isinstance(error, HTTPException):
                yield {"type": "error", "status": error.status_code, "detail": error.detail}
            elif error is not None:
                logger.error("VLM stream failed", exc_info=error)
                yield {"type": "error", "status": 503, "detail": UNAVAILABLE}
            else:
                yield {"type": "done", "request_id": request_id, "captured_at": captured_at.isoformat(),
                       **job.result()}
        finally:
            job.cancel()  # the client left: stop the model

    async def warm_up(self):
        """Load the model (with its vision encoder) right after server start,
        so the first phone request does not pay the cold load. One tiny image,
        one output token. Never raises and never takes the request slot: a
        real request arriving meanwhile simply waits in the model server."""
        image = io.BytesIO()
        Image.new("RGB", (32, 32), "gray").save(image, "JPEG")
        payload = self._payload(image.getvalue(), "Опиши снимок.", max_tokens=1, stream=False)
        limit = max(self.settings.timeout_seconds, 90)
        started = time.perf_counter()
        try:
            async with asyncio.timeout(limit):
                async with self._client(limit) as client:
                    response = await client.post(self._chat_url, json=payload)
                    response.raise_for_status()
                    load_ms = round(response.json().get("load_duration", 0) / 1e6, 2)
        except (TimeoutError, httpx.HTTPError, ValueError, AttributeError) as error:
            return {"status": "failed", "error": type(error).__name__}
        return {"status": "ok", "model": self.settings.model, "engine": self.settings.engine, "load_ms": load_ms,
                "warmup_ms": round((time.perf_counter() - started) * 1000, 2)}

    def cancel(self, request_id, owner):
        job = self.jobs.get(request_id)
        if job and job[0] == owner:
            job[1].cancel()
            return True
        return False


class VlmNetworkAndBodyLimit:
    """Restrict the server to trusted LANs and paired phones, and cap request
    bodies BEFORE multipart spooling.

    LAN clients must send ``X-Navi-Token`` (pairing.py); loopback clients, such
    as the website on this machine, need no token."""
    def __init__(self, app, settings, extra_limits=None):
        self.app, self.settings = app, settings
        self.networks = [ipaddress.ip_network(value.strip(), strict=False) for value in settings.allowed_networks.split(",")]
        # Path prefix -> max body bytes; /vlm/ stays below UploadFile's 1 MiB spool threshold.
        self.limits = {"/vlm/": settings.max_image_bytes + 32768, **(extra_limits or {})}

    def _limit(self, path):
        return next((limit for prefix, limit in self.limits.items() if path.startswith(prefix)), None)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        from starlette.responses import JSONResponse
        try:
            address = ipaddress.ip_address(scope.get("client", ("", 0))[0])
            allowed = any(address in network for network in self.networks)
        except ValueError:
            allowed = False
        if not allowed:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse({"detail": "Trusted LAN only"}, status_code=403)(scope, receive, send)
        headers = dict(scope["headers"])
        if not address.is_loopback and not pairing.token_ok(self.settings.pairing_code,
                                                            headers.get(pairing.TOKEN_HEADER)):
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse({"detail": "Pairing code required"}, status_code=401)(scope, receive, send)
        limit = self._limit(scope["path"]) if scope["type"] == "http" else None
        if limit is None:
            return await self.app(scope, receive, send)
        try:
            if int(headers.get(b"content-length", b"0")) > limit:
                return await JSONResponse({"detail": "Image too large"}, status_code=413)(scope, receive, send)
        except ValueError:
            return await JSONResponse({"detail": "Invalid content length"}, status_code=400)(scope, receive, send)
        total, body_done = 0, False

        async def limited_receive():
            nonlocal total, body_done
            if body_done:
                # After the body only a disconnect can arrive, possibly long
                # after: a streamed answer must not be cut by the body timeout.
                return await receive()
            try:
                async with asyncio.timeout(5):
                    message = await receive()
            except TimeoutError:
                raise HTTPException(408, "Request body timeout") from None
            total += len(message.get("body", b""))
            if total > limit:
                raise HTTPException(413, "Image too large")
            body_done = message.get("type") != "http.request" or not message.get("more_body", False)
            return message

        await self.app(scope, limited_receive, send)
