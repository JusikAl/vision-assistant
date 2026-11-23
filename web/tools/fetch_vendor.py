"""Download pinned upstream release assets; no Node/npm/build pipeline."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent / "static" / "vendor"
FILES = {
    "bootstrap.min.css": "https://raw.githubusercontent.com/twbs/bootstrap/v5.3.8/dist/css/bootstrap.min.css",
    "bootstrap.bundle.min.js": "https://raw.githubusercontent.com/twbs/bootstrap/v5.3.8/dist/js/bootstrap.bundle.min.js",
    "bootstrap.LICENSE": "https://raw.githubusercontent.com/twbs/bootstrap/v5.3.8/LICENSE",
    "htmx.min.js": "https://raw.githubusercontent.com/bigskysoftware/htmx/v2.0.8/dist/htmx.min.js",
    "htmx.LICENSE": "https://raw.githubusercontent.com/bigskysoftware/htmx/v2.0.8/LICENSE",
}


def download(item):
    name, url = item
    with urlopen(url, timeout=40) as response:
        content = response.read()
    (ROOT / name).write_bytes(content)
    return f"{hashlib.sha256(content).hexdigest()}  {name}"


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        sums = list(pool.map(download, FILES.items()))
    (ROOT / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    print("Downloaded pinned Bootstrap 5.3.8 and HTMX 2.0.8, including licenses.")
