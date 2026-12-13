"""Fetches the map zones for a walk after the fact, for geo_replay.py --zones.

For a build without the website (no NAVI_CLOUD_URL) the phone's experiment log
has GPS on every frame but no map responses. This script walks the GPS track
on the same schedule as GeoZoneService (a query every query_interval_s, or
after a move of query_move_m, only while the fix is fresher than
max_fix_age_s; radius radius_m + fetch_margin_m) and asks the website's own
zone code (web/mobile_api/zones.py: OSM Overpass, 2GIS when web/.env has
DGIS_API_KEY) for each point. Output lines have the shape of the app's
"zones" records, with t = the query time:

    {"type": "zones", "t": <epoch ms>, "query_lat": .., "query_lon": ..,
     "radius_m": 60, "ok": true, "source": "pc_after_walk", "response": {...}}

Only successful answers are written: a point whose fetch failed leaves the
data to age as it would on the phone (stale after max_data_age_s -> "other").

--area FILE takes the zones from one saved Overpass answer for the whole
district ([out:json] ... out geom) instead of a request per point, so the map
server sees only a coarse rectangle, never the track. The same website code
reads the elements and cuts them to each circle; 2GIS is not used. Points
outside the rectangle would silently get no zones: take it wider than the walk.

Needs the website's Python (Django, httpx):

    web\\.venv\\Scripts\\python.exe tool/geo_fetch_zones.py --app-log geo-20261210-101500Z.jsonl --out clip1.zones.jsonl
    web\\.venv\\Scripts\\python.exe tool/geo_fetch_zones.py --gpx clip1.gpx --out clip1.zones.jsonl
    python tool/geo_replay.py --video clip1.mp4 --app-log geo-...jsonl --zones clip1.zones.jsonl --events clip1.csv ...
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import safety_config  # noqa: E402
from geo_replay import Fix, distance_m, gps_from_gpx, gps_from_log, load_jsonl  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def query_points(fixes: list[Fix], geo: dict) -> list[Fix]:
    """Fixes at which GeoZoneService would send a map query.

    The phone checks on every fix and on a 1 s timer; a fix arrives about once
    a second, so checking at fix times gives the same queries (the timer only
    matters when fixes stop, and then the fix goes stale within
    max_fix_age_s and the phone stops asking).
    """
    interval_ms = geo["query_interval_s"] * 1000
    queries: list[Fix] = []
    for fix in sorted(fixes, key=lambda f: f.t_ms):
        last = queries[-1] if queries else None
        if (last is None or fix.t_ms - last.t_ms >= interval_ms
                or distance_m((last.lat, last.lon), (fix.lat, fix.lon)) > geo["query_move_m"]):
            queries.append(fix)
    return queries


def website_nearby():
    """web/mobile_api/zones.nearby with the website's settings (web/.env)."""
    web = ROOT / "web"
    sys.path.insert(0, str(web))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    # The website answers a phone within 5 s; offline there is time to wait
    # for a busy public Overpass instance (OVERPASS_URL picks another mirror).
    os.environ.setdefault("OVERPASS_TIMEOUT_SECONDS", "25")
    try:
        import django
        django.setup()
        from mobile_api import zones
    except ImportError as exc:
        raise SystemExit(f"{exc}: run with the website's Python, web\\.venv\\Scripts\\python.exe") from exc
    return zones.nearby, zones.ZonesError


def area_nearby(path: Path):
    """``nearby`` over a saved Overpass answer (--area); no network."""
    website_nearby()  # sets Django up, which mobile_api.zones needs
    from mobile_api import zones
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not data.get("elements") or data.get("remark"):  # "remark": the server gave up half-way
        raise SystemExit(f"{path}: not a complete Overpass answer ({data.get('remark') or 'no elements'})")
    features = zones.osm_features(data)

    def nearby(center, radius):
        return {"type": "FeatureCollection",
                "features": [f for f in features if zones.distance_to_feature_m(center, f) <= radius],
                "sources": {"osm": {"ok": True, "count": len(features)}, "2gis": {"ok": False, "error": "not_used"}},
                "osm_base": data.get("osm3s", {}).get("timestamp_osm_base"),
                "center": {"lat": center[0], "lon": center[1]}, "radius_m": radius, "cached": True}
    return nearby, zones.ZonesError


def fetch_all(queries: list[Fix], radius: int, nearby, error_type, retries: int = 3,
              pause_s: float = 2.0, log=print) -> tuple[list[dict], list[dict]]:
    records, failed = [], []
    for i, fix in enumerate(queries, 1):
        base = {"type": "zones", "t": round(fix.t_ms), "query_lat": fix.lat, "query_lon": fix.lon,
                "query_accuracy_m": fix.accuracy_m, "radius_m": radius}
        for attempt in range(retries):
            try:
                response = nearby((fix.lat, fix.lon), radius)
            except error_type as exc:
                error = str(exc)
                if attempt + 1 < retries:
                    time.sleep(pause_s * (attempt + 1))
                continue
            records.append({**base, "ok": True, "source": "pc_after_walk", "response": response})
            break
        else:
            failed.append({**base, "error": error})
            log(f"  {i}/{len(queries)}: failed ({error})")
            continue
        if i % 20 == 0 or i == len(queries):
            log(f"  {i}/{len(queries)} queries")
    return records, failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--app-log", type=Path, help="the app's geo experiment JSONL (GPS on every frame)")
    source.add_argument("--gpx", type=Path, help="GPS track instead of the app log")
    parser.add_argument("--gpx-accuracy", type=float, default=5.0, help="metres, when the GPX has no hdop")
    parser.add_argument("--out", type=Path, required=True, help="zones JSONL for geo_replay.py --zones")
    parser.add_argument("--area", type=Path, help="saved Overpass JSON of the district: no requests per point")
    parser.add_argument("--retries", type=int, default=4, help="attempts per point (public Overpass is often busy)")
    parser.add_argument("--pause", type=float, default=5.0, help="seconds before the 2nd attempt, growing after")
    args = parser.parse_args(argv)

    geo = safety_config.load_config()["geo"]
    fixes = gps_from_gpx(args.gpx, args.gpx_accuracy) if args.gpx else gps_from_log(load_jsonl(args.app_log))
    if not fixes:
        raise SystemExit("no GPS fixes: was location on and the experiment log enabled?")
    queries = query_points(fixes, geo)
    radius = round(geo["radius_m"] + geo["fetch_margin_m"])
    span_s = (fixes[-1].t_ms - fixes[0].t_ms) / 1000
    print(f"{len(fixes)} fixes over {span_s:.0f} s -> {len(queries)} map queries, radius {radius} m")

    nearby, error_type = area_nearby(args.area) if args.area else website_nearby()
    records, failed = fetch_all(queries, radius, nearby, error_type, args.retries, args.pause)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as out:
        for record in records:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    zones = {}
    for record in records:
        for feature in record["response"].get("features", []):
            zones[feature.get("zone")] = zones.get(feature.get("zone"), 0) + 1
    print(f"wrote {len(records)} responses to {args.out}; features seen per zone: {zones}")
    if failed:
        print(f"{len(failed)} queries failed (data ages out there, as on the phone); rerun later to fill them")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
