"""Read-only integrity audit for TZ19; no migrations or data writes."""
import json
from tz18_verify_data import ROOT, snapshot

if __name__ == "__main__":
    path = ROOT / "docs" / "TZ19_DATA_CHECK.json"
    current = snapshot()
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"before": current}
    if path.exists():
        data.update(after=current, unchanged=data["before"] == current)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if data.get("unchanged") is False:
        raise SystemExit("Application data changed; inspect fingerprints.")
    print("Application tables:", len(current), "unchanged:", data.get("unchanged", "baseline saved"))
