"""Read-only before/after fingerprints for application tables; never prints row data."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.db import connection


def snapshot():
    prefixes = ("accounts_", "analyses_", "experiments_", "core_", "reports_", "community_", "feedback_", "releases_")
    result = {}
    with connection.cursor() as cursor:
        for name in connection.introspection.table_names():
            if name.startswith(prefixes):
                cursor.execute("SELECT count(*), md5(COALESCE(jsonb_agg(to_jsonb(t) ORDER BY t.id)::text, '[]')) FROM " + connection.ops.quote_name(name) + " t")
                count, digest = cursor.fetchone()
                result[name] = {"count": count, "md5": digest}
    return result


if __name__ == "__main__":
    path = ROOT / "docs" / "TZ18_DATA_CHECK.json"
    current = snapshot()
    if not path.exists():
        path.write_text(json.dumps({"before": current}, indent=2) + "\n", encoding="utf-8")
        print("Baseline saved for", len(current), "application tables")
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(after=current, unchanged=data["before"] == current)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if not data["unchanged"]:
            sys.exit("Application data changed. Inspect the fingerprints; no data was modified by this helper.")
        print("All", len(current), "application tables unchanged")
