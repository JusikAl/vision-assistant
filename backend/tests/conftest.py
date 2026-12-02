"""Make backend modules (server, vlm_service, ...) importable from tests/."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
