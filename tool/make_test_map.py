"""Builds assets/test_map/zones.json: the zones the test mode uses on the phone
when there is no website (lib/services/test_session/saved_map_zones.dart).

Input is one saved Overpass answer for a rectangle around the route, as
tool/geo_fetch_zones.py --area reads it. The website's own rules
(web/mobile_api/zones.py) decide which element is which zone, so the phone
sees the same objects as it would through the website's OpenStreetMap source.

    web\\.venv\\Scripts\\python.exe tool/make_test_map.py \\
        --area experiments/field/2026-12-12/osm_area.json --bbox 43.23 76.91 43.25 76.94

--bbox is the rectangle of the query (south west north east). Outside it the
app reports "no data" instead of "nothing around".
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from geo_fetch_zones import website_nearby  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "assets" / "test_map" / "zones.json"


def build(area: dict, bbox: list[float]) -> dict:
    website_nearby()  # sets Django up, which mobile_api.zones needs
    from mobile_api import zones
    if not area.get("elements") or area.get("remark"):  # "remark": the server gave up half-way
        raise SystemExit(f"not a complete Overpass answer ({area.get('remark') or 'no elements'})")
    south, west, north, east = bbox
    if not (south < north and west < east):
        raise SystemExit("--bbox is south west north east")
    return {"attribution": "© OpenStreetMap contributors, ODbL",
            "osm_base": area.get("osm3s", {}).get("timestamp_osm_base"),
            "bbox": bbox, "features": zones.osm_features(area)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--area", type=Path, required=True)
    parser.add_argument("--bbox", type=float, nargs=4, required=True, metavar=("S", "W", "N", "E"))
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    result = build(json.loads(args.area.read_text(encoding="utf-8")), args.bbox)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n",
                        encoding="utf-8", newline="\n")
    counts = collections.Counter(f["zone"] for f in result["features"])
    print(f"{args.out}: {args.out.stat().st_size} bytes, {dict(counts)}, OSM {result['osm_base']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
