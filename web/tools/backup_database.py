"""Create a private PostgreSQL custom-format backup without printing credentials."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.conf import settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", default=r"C:\Program Files\PostgreSQL\18\bin")
    args = parser.parse_args()
    config = settings.DATABASES["default"]
    directory = ROOT / ".postgres-local" / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ("navisense-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".dump")
    executable = Path(args.bin) / ("pg_dump.exe" if os.name == "nt" else "pg_dump")
    env = {**os.environ, "PGPASSWORD": config["PASSWORD"]}
    result = subprocess.run([str(executable), "--host", config["HOST"], "--port", str(config["PORT"]),
                             "--username", config["USER"], "--dbname", config["NAME"], "--format=custom", "--file", str(target)],
                            env=env, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode:
        sys.exit("Backup failed. Check PostgreSQL connectivity and pg_dump version. No migration was run.")
    if os.name != "nt":
        target.chmod(0o600)
    print(f"Backup created: {target} ({target.stat().st_size} bytes). Keep this ignored directory private.")


if __name__ == "__main__":
    main()
