"""Reads the folders of the app's test mode (lib/services/test_session):
``session_<date>_<time>/`` or the zip sent by «Экспорт сессии», as it is.

Every time column is SystemClock.elapsedRealtime() in milliseconds (``t_ms``,
``t_..._ms``) or wall-clock UTC milliseconds (``wall_ms``). An empty cell is
None.
"""
from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from pathlib import Path


class Session:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._zip = None
        if self.path.is_dir():
            files = {p.relative_to(self.path).as_posix(): p for p in self.path.rglob("*") if p.is_file()}
        elif zipfile.is_zipfile(self.path):
            self._zip = zipfile.ZipFile(self.path)
            # The archive has one folder, named as the session.
            files = {name.split("/", 1)[1]: name for name in self._zip.namelist()
                     if "/" in name and not name.endswith("/")}
        else:
            raise SystemExit(f"{self.path}: neither a session folder nor its zip")
        self.files = files
        if "session.json" not in files:
            raise SystemExit(f"{self.path}: no session.json, not a test-mode session")
        self.info = json.loads(self.text("session.json"))
        self.name = self.info.get("name") or self.path.stem

    def text(self, name: str) -> str:
        source = self.files[name]
        raw = self._zip.read(source) if self._zip else source.read_bytes()
        return raw.decode("utf-8-sig")

    def rows(self, name: str) -> list[dict]:
        """CSV rows; a last line cut off by a crash is dropped."""
        if name not in self.files:
            return []
        reader = csv.DictReader(io.StringIO(self.text(name), newline=""))
        return [{k: (v if v != "" else None) for k, v in row.items()}
                for row in reader if None not in row and None not in row.values()]

    def jsonl(self) -> list[dict]:
        """Records of the app's older experiment log, kept in the same folder."""
        records = []
        for name in sorted(self.files):
            if name.startswith("geo-") and name.endswith(".jsonl"):
                for line in self.text(name).splitlines():
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        return records

    @property
    def run(self) -> dict:
        """Settings of the detection run; empty when detection never started."""
        return self.info.get("run") or {}


def number(value):
    """A CSV cell as a float, None when empty."""
    return None if value is None else float(value)


def percentile(values, q: float):
    """Nearest rank, as in tool/review/geo_modes_replay.py."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def wilson(hits: int, n: int) -> tuple[float, float] | None:
    """95 % confidence interval of a share."""
    if n == 0:
        return None
    z = 1.959964
    p = hits / n
    middle = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z / (1 + z * z / n) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, middle - half), min(1.0, middle + half)


def share(hits: int, n: int) -> dict:
    interval = wilson(hits, n)
    return {"hits": hits, "n": n, "share": round(hits / n, 4) if n else None,
            "ci95": [round(v, 4) for v in interval] if interval else None}


def share_text(value: dict) -> str:
    if not value["n"]:
        return "нет данных"
    low, high = value["ci95"]
    return f"{value['hits']}/{value['n']} = {value['share']:.1%} (95 % ДИ {low:.0%}–{high:.0%})"
