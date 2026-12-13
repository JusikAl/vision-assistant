"""Tests for geo_fetch_zones.py: the query schedule matches GeoZoneService and
the written records feed geo_replay.py --zones."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geo_fetch_zones as fetch  # noqa: E402
import geo_replay as replay  # noqa: E402
import safety_config  # noqa: E402

GEO = safety_config.load_config()["geo"]
LAT, LON = 43.2380, 76.9450
T0 = 1_765_360_000_000
METRE_LAT = 1 / 110_540  # degrees of latitude per metre


def fix(second, metres_north=0.0, accuracy=5.0):
    return replay.Fix(T0 + second * 1000, LAT + metres_north * METRE_LAT, LON, accuracy)


def test_queries_every_interval_while_standing():
    fixes = [fix(s) for s in range(0, 21)]
    times = [(f.t_ms - T0) / 1000 for f in fetch.query_points(fixes, GEO)]
    assert times == [0, 5, 10, 15, 20]


def test_queries_after_a_move_before_the_interval():
    # 4 m/s: more than 10 m every 3 s, so the move triggers before the 5 s interval
    fixes = [fix(s, 4.0 * s) for s in range(0, 8)]
    times = [(f.t_ms - T0) / 1000 for f in fetch.query_points(fixes, GEO)]
    assert times == [0, 3, 6]  # 12 m after 3 s, 12 m after 6 s


def test_failed_points_are_not_written_and_records_replay():
    crossing = {"type": "Feature", "zone": "crossing", "source": "osm",
                "geometry": {"type": "Point", "coordinates": [LON, LAT + 5 * METRE_LAT]}}
    calls = []

    class Busy(Exception):
        pass

    def nearby(center, radius):
        calls.append(center)
        if len(calls) == 2:
            raise Busy("503 upstream_busy")
        return {"type": "FeatureCollection", "features": [crossing], "radius_m": radius}

    queries = [fix(0), fix(5)]
    records, failed = fetch.fetch_all(queries, 60, nearby, Busy, retries=2, pause_s=0, log=lambda *_: None)
    assert len(records) == 2 and not failed  # the second point succeeded on its retry
    assert all(r["ok"] and r["type"] == "zones" for r in records)

    timeline = replay.ZoneTimeline([fix(s) for s in range(0, 8)],
                                   [(r["t"], replay.features_from(r["response"])) for r in records], GEO)
    assert timeline.at(T0 + 3000) == ("crossing", "map")

    def always_busy(center, radius):
        raise Busy("503 upstream_busy")

    records, failed = fetch.fetch_all(queries, 60, always_busy, Busy, retries=2, pause_s=0, log=lambda *_: None)
    assert records == [] and len(failed) == 2 and failed[0]["error"] == "503 upstream_busy"


def test_zones_from_a_saved_district_need_no_network(tmp_path):
    pytest.importorskip("django")
    pytest.importorskip("httpx")
    area = tmp_path / "area.json"
    area.write_text(json.dumps({"osm3s": {"timestamp_osm_base": "2026-12-12T00:00:00Z"}, "elements": [
        {"type": "node", "lat": LAT + 20 * METRE_LAT, "lon": LON, "tags": {"highway": "crossing"}},
        {"type": "node", "lat": LAT + 500 * METRE_LAT, "lon": LON, "tags": {"highway": "bus_stop"}},
        {"type": "way", "tags": {"highway": "residential"}, "geometry": [
            {"lat": LAT + 40 * METRE_LAT, "lon": LON - 0.01}, {"lat": LAT + 40 * METRE_LAT, "lon": LON + 0.01}]},
    ]}), encoding="utf-8")
    nearby, _ = fetch.area_nearby(area)
    found = nearby((LAT, LON), 60)["features"]
    assert sorted(f["zone"] for f in found) == ["crossing", "roadway"]  # the stop is 500 m away
    area.write_text('{"elements": [], "remark": "runtime error: timed out"}', encoding="utf-8")
    with pytest.raises(SystemExit):
        fetch.area_nearby(area)
