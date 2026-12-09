"""Make backend modules (server, vlm_service, ...) importable from tests/."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# VLM_ENGINE=auto would pick llama-server on a PC where Ollama's files are
# found; tests use mock model servers and must not depend on what is installed.
os.environ["VLM_ENGINE"] = "ollama"
