"""Starts llama.cpp's llama-server for Qwen3-VL, reusing what Ollama installed.

Ollama gives every image at least 1024 vision tokens (it launches its bundled
llama-server with --image-min-tokens 1024), and reading those tokens was half
of each answer on a phone frame. The same llama-server binary and the same
model files started here with --image-min-tokens 256 read a 640x480 frame at
its own resolution (about 300 tokens): a full answer in 1.4 s instead of 2.1 s
on an RTX 3050 Laptop, with the same objects named
(docs/sist2027_experiments.md, section 6).

Nothing is downloaded. Paths come from the environment or from the Ollama
install:
  VLM_LLAMA_SERVER  llama-server executable (default: Ollama's bundled one)
  VLM_LLAMA_LIBS    folder with the GPU backend, used as working directory and
                    put first on PATH (default: cuda_v13, cuda_v12 or vulkan
                    next to the executable)
  VLM_LLAMA_MODEL   model GGUF        } default: the blobs of the Ollama model
  VLM_LLAMA_MMPROJ  vision projector  } (OLLAMA_MODELS or ~/.ollama/models)
  VLM_LLAMA_LOG     server log file (default: backend/llama-server.log)
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

GPU_FOLDERS = ("cuda_v13", "cuda_v12", "vulkan")
LOG_PATH = Path(__file__).resolve().parent / "llama-server.log"


@dataclass(frozen=True)
class LlamaFiles:
    server: Path
    libs: Path
    model: Path
    mmproj: Path


def _server_path(env) -> Path | None:
    if env.get("VLM_LLAMA_SERVER"):
        return Path(env["VLM_LLAMA_SERVER"])
    candidates = []
    if env.get("LOCALAPPDATA"):
        candidates.append(Path(env["LOCALAPPDATA"]) / "Programs" / "Ollama" / "lib" / "ollama" / "llama-server.exe")
    candidates += [Path("/usr/local/lib/ollama/llama-server"), Path("/usr/lib/ollama/llama-server")]
    found = shutil.which("llama-server")
    if found:
        candidates.append(Path(found))
    return next((path for path in candidates if path.is_file()), None)


def _libs_path(server: Path, env) -> Path:
    if env.get("VLM_LLAMA_LIBS"):
        return Path(env["VLM_LLAMA_LIBS"])
    return next((server.parent / name for name in GPU_FOLDERS if (server.parent / name).is_dir()), server.parent)


def ollama_blobs(model: str, env=os.environ) -> tuple[Path, Path] | None:
    """(model GGUF, vision projector) of an Ollama model such as
    qwen3-vl:2b-instruct, read from its manifest; None when not pulled."""
    root = Path(env.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
    name, _, tag = model.partition(":")
    namespace, _, repo = name.rpartition("/")
    manifest = root / "manifests" / "registry.ollama.ai" / (namespace or "library") / repo / (tag or "latest")
    try:
        layers = json.loads(manifest.read_text(encoding="utf-8"))["layers"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    digests = {layer.get("mediaType"): layer.get("digest", "") for layer in layers if isinstance(layer, dict)}
    blobs = [root / "blobs" / digests.get(f"application/vnd.ollama.image.{kind}", "").replace(":", "-")
             for kind in ("model", "projector")]
    return (blobs[0], blobs[1]) if all(blob.name and blob.is_file() for blob in blobs) else None


def find_files(model: str, env=os.environ) -> LlamaFiles | None:
    """Everything llama-server needs, or None when something is missing."""
    server = _server_path(env)
    if server is None or not server.is_file():
        return None
    if env.get("VLM_LLAMA_MODEL") and env.get("VLM_LLAMA_MMPROJ"):
        weights = Path(env["VLM_LLAMA_MODEL"]), Path(env["VLM_LLAMA_MMPROJ"])
        if not all(path.is_file() for path in weights):
            return None
    else:
        weights = ollama_blobs(model, env)
        if weights is None:
            return None
    return LlamaFiles(server, _libs_path(server, env), *weights)


def command(files: LlamaFiles, url: str, *, num_ctx: int, image_tokens: int) -> list[str]:
    address = urlparse(url)
    return [str(files.server), "--model", str(files.model), "--mmproj", str(files.mmproj),
            "--host", address.hostname, "--port", str(address.port or 80),
            # One request at a time, like the backend's single VLM slot.
            "-c", str(num_ctx), "-np", "1", "-b", "512", "-ub", "512", "-ngl", "99",
            # Ollama's own settings for this model: ChatML prompt, no Jinja.
            "--no-jinja", "--chat-template", "chatml",
            "--image-min-tokens", str(image_tokens), "--no-webui", "--offline"]


class LlamaServer:
    """One llama-server child process; an already running server on the same
    port (e.g. left by a killed backend) is reused instead."""

    def __init__(self, files: LlamaFiles | None, url: str, *, num_ctx: int, image_tokens: int,
                 log_path: Path | None = None, transport=None):
        self.files, self.url = files, url.rstrip("/")
        self.num_ctx, self.image_tokens = num_ctx, image_tokens
        self.log_path = Path(log_path or os.getenv("VLM_LLAMA_LOG") or LOG_PATH)
        self.transport = transport
        self.process: subprocess.Popen | None = None

    async def healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=2, trust_env=False) as client:
                return (await client.get(self.url + "/health")).status_code == 200
        except httpx.HTTPError:
            return False

    async def start(self, timeout: float = 180) -> dict:
        """Never raises: the backend keeps serving detection without the VLM."""
        if await self.healthy():
            return {"status": "reused", "url": self.url}
        if self.files is None:
            return {"status": "failed", "error": "llama-server or model files not found"}
        started = time.perf_counter()
        env = {**os.environ, "PATH": os.pathsep.join([str(self.files.libs), str(self.files.server.parent),
                                                      os.environ.get("PATH", "")])}
        try:
            # The child shares the backend's console: Ctrl+C or closing the
            # window ends both. A backend killed outright leaves it running,
            # and the next start reuses it.
            with open(self.log_path, "ab") as log:
                self.process = subprocess.Popen(
                    command(self.files, self.url, num_ctx=self.num_ctx, image_tokens=self.image_tokens),
                    cwd=self.files.libs, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        except OSError as error:
            return {"status": "failed", "error": f"{type(error).__name__}: {error}"}
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                code, self.process = self.process.returncode, None
                return {"status": "failed", "error": f"llama-server exited with {code}, see {self.log_path}"}
            if await self.healthy():
                return {"status": "started", "url": self.url, "pid": self.process.pid,
                        "image_min_tokens": self.image_tokens, "libs": self.files.libs.name,
                        "load_ms": round((time.perf_counter() - started) * 1000, 2)}
            await asyncio.sleep(0.25)
        await self.stop()
        return {"status": "failed", "error": f"llama-server did not load in {timeout:.0f} s, see {self.log_path}"}

    async def stop(self):
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            await asyncio.to_thread(process.wait, 10)
        except subprocess.TimeoutExpired:
            process.kill()
