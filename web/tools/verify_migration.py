"""Apply additive web migrations and verify existing application rows are unchanged.

Run backup_database.py first. Does not back up or restore files, and never prints rows.
"""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.core.management import call_command
from django.db import connection

TABLES = ["accounts_user", "analyses_analysis", "analyses_detection", "analyses_uploadedimage",
          "analyses_vlmresult", "experiments_experiment", "experiments_experimentanalysis", "core_auditlog"]


def snapshot():
    result = {}
    with connection.cursor() as cursor:
        for name in TABLES:
            cursor.execute("SELECT count(*), md5(COALESCE(jsonb_agg(to_jsonb(t) ORDER BY t.id)::text, '[]')) FROM "
                           + connection.ops.quote_name(name) + " t")
            count, digest = cursor.fetchone()
            result[name] = {"count": count, "md5": digest}
    return result


if __name__ == "__main__":
    before = snapshot()
    call_command("migrate", interactive=False)
    after = snapshot()
    output = {"unchanged": before == after, "before": before, "after": after}
    (ROOT / "docs" / "tz17-migration-check.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    if before != after:
        sys.exit("Existing data changed. Inspect the migration check and backup before continuing.")
    print("Existing application rows unchanged:", {name: row["count"] for name, row in after.items()})
