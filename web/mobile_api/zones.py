"""Map objects near the user for the geo-adaptive safety thresholds.

The app asks every few seconds for objects within R (+ margin) and classifies
its own position into a zone: crossing, roadway, stop, entrance. Sources:

* OpenStreetMap (Overpass API): roads (as lines), pedestrian crossings, stops
  and entrances. 2GIS Places API has no roadway geometry or pedestrian
  crossings, so roads and crossings come only from OSM.
* 2GIS Places API 3.0, when the server has a key: public transport stops
  (type=station) and building entrances (links.entrances of buildings).

Responses are cached per ~100 m cell, so a walking user hits the upstream APIs
about once per cell; features are then cut to the requested circle. Nothing
here is stored with the user: ApiCall records only that a request was made.

Output (also saved verbatim by the app for the replay tool):
    {"type": "FeatureCollection", "features": [{"type": "Feature",
      "zone": "crossing", "source": "osm", "kind": "highway=crossing",
      "geometry": {"type": "Point", "coordinates": [lon, lat]}}, ...],
     "sources": {"osm": {"ok": true, "count": 12}, "2gis": {...}},
     "center": {"lat": .., "lon": ..}, "radius_m": 60, "cached": false}
"""
import json
import math
import re

import httpx
from django.conf import settings
from django.core.cache import cache

from . import dgis

CELL_DEG = 0.001  # ~111 m north-south; the cache unit.
CELL_HALF_DIAGONAL_M = 80
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_FEATURES = 2000
MAX_LINE_POINTS = 500
ZONES = ("crossing", "roadway", "stop", "entrance")

# Roads with car traffic. Service roads (yards, parking aisles), tracks and
# pedestrian ways are not "проезжая часть" for this experiment.
ROAD_TYPES = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
              "residential", "living_street", "road")
ROAD_PATTERN = "^(" + "|".join(ROAD_TYPES) + ")(_link)?$"
WKT_POINT = re.compile(r"^\s*POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)\s*$", re.I)


class ZonesError(Exception):
    def __init__(self, status, code):
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


def overpass_query(lat, lon, radius):
    around = f"(around:{int(radius)},{lat:.6f},{lon:.6f})"
    return (
        f"[out:json][timeout:{int(settings.OVERPASS_TIMEOUT_SECONDS)}];("
        f'way["highway"~"{ROAD_PATTERN}"]{around};'
        f'node["highway"="crossing"]{around};'
        f'node["crossing"]["crossing"!="no"]{around};'
        f'way["footway"="crossing"]{around};'
        f'way["cycleway"="crossing"]{around};'
        f'node["highway"="bus_stop"]{around};'
        f'node["railway"="tram_stop"]{around};'
        f'nwr["public_transport"="platform"]{around};'
        f'node["entrance"]["entrance"!="no"]{around};'
        ");out geom qt;"
    )


def _fetch_json(request, transport, *, auth_errors=False):
    try:
        with httpx.Client(transport=transport, timeout=httpx.Timeout(settings.OVERPASS_TIMEOUT_SECONDS + 2, connect=5),
                          trust_env=False, follow_redirects=False) as client:
            response = client.send(request, stream=True)
            try:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ZonesError(502, "oversized")
                status = response.status_code
            finally:
                response.close()
    except httpx.TimeoutException as exc:
        raise ZonesError(504, "timeout") from exc
    except httpx.HTTPError as exc:
        raise ZonesError(502, "network") from exc
    if auth_errors and status in (401, 403):
        raise ZonesError(503, "server_key_rejected")
    if status == 429:
        raise ZonesError(503, "upstream_busy")
    if status != 200:
        raise ZonesError(502, "upstream_error")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError) as exc:
        raise ZonesError(502, "bad_json") from exc
    if not isinstance(data, dict):
        raise ZonesError(502, "bad_json")
    return data


def _coord(lat, lon):
    for value in (lat, lon):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return [round(float(lon), 7), round(float(lat), 7)]


def _feature(zone, source, kind, points):
    points = [p for p in points if p is not None][:MAX_LINE_POINTS]
    if not points:
        return None
    geometry = ({"type": "Point", "coordinates": points[0]} if len(points) == 1
                else {"type": "LineString", "coordinates": points})
    return {"type": "Feature", "zone": zone, "source": source, "kind": kind, "geometry": geometry}


def osm_zone(element):
    """(zone, kind) of an Overpass element, or None. One element gets one zone:
    the first that applies in the app's priority order."""
    tags = element.get("tags") if isinstance(element.get("tags"), dict) else {}
    kind = element.get("type")
    highway = str(tags.get("highway", ""))
    if highway == "crossing" or (kind == "node" and tags.get("crossing") not in (None, "no")):
        return "crossing", "highway=crossing" if highway == "crossing" else f"crossing={tags['crossing']}"
    if kind == "way" and (tags.get("footway") == "crossing" or tags.get("cycleway") == "crossing"):
        return "crossing", "footway=crossing"
    if kind == "way" and re.match(ROAD_PATTERN, highway):
        return "roadway", f"highway={highway}"
    if highway == "bus_stop" or tags.get("railway") == "tram_stop" or tags.get("public_transport") == "platform":
        return "stop", "highway=bus_stop" if highway == "bus_stop" else "public_transport=platform"
    if tags.get("entrance") not in (None, "no"):
        return "entrance", f"entrance={tags['entrance']}"
    return None


def osm_features(data):
    elements = data.get("elements") if isinstance(data.get("elements"), list) else []
    features = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        zone = osm_zone(element)
        if zone is None:
            continue
        if element.get("type") == "node":
            points = [_coord(element.get("lat"), element.get("lon"))]
        else:
            geometry = element.get("geometry") if isinstance(element.get("geometry"), list) else []
            points = [_coord(p.get("lat"), p.get("lon")) for p in geometry if isinstance(p, dict)]
            if not points and isinstance(element.get("center"), dict):
                points = [_coord(element["center"].get("lat"), element["center"].get("lon"))]
        feature = _feature(zone[0], "osm", zone[1], points)
        if feature:
            features.append(feature)
    return features


def fetch_osm(lat, lon, radius, transport=None):
    request = httpx.Request("POST", settings.OVERPASS_URL, data={"data": overpass_query(lat, lon, radius)},
                            headers={"User-Agent": settings.OVERPASS_USER_AGENT})
    return osm_features(_fetch_json(request, transport))


def _dgis_items(params, transport):
    request = httpx.Request("GET", dgis.PLACES_URL, params={**params, "key": settings.DGIS_API_KEY})
    data = _fetch_json(request, transport, auth_errors=True)
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    items = result.get("items") if isinstance(result.get("items"), list) else []
    return [item for item in items if isinstance(item, dict)]


def _wkt_point(text):
    match = WKT_POINT.match(text) if isinstance(text, str) else None
    return _coord(float(match.group(2)), float(match.group(1))) if match else None


def fetch_dgis(lat, lon, radius, transport=None):
    """Stops and building entrances. 2GIS allows radius <= 2000 without `q`."""
    base = {"point": f"{lon:.6f},{lat:.6f}", "radius": str(min(int(radius), 2000)),
            "page_size": "50", "locale": "ru_KZ"}
    features = []
    for item in _dgis_items({**base, "type": "station", "fields": "items.point"}, transport):
        point = item.get("point") if isinstance(item.get("point"), dict) else {}
        feature = _feature("stop", "2gis", "station", [_coord(point.get("lat"), point.get("lon"))])
        if feature:
            features.append(feature)
    for item in _dgis_items({**base, "type": "building", "fields": "items.point,items.links"}, transport):
        links = item.get("links") if isinstance(item.get("links"), dict) else {}
        entrances = links.get("entrances") if isinstance(links.get("entrances"), list) else []
        for entrance in entrances:
            geometry = entrance.get("geometry") if isinstance(entrance, dict) else None
            raw_points = geometry.get("points") if isinstance(geometry, dict) else None
            for raw in raw_points if isinstance(raw_points, list) else []:
                feature = _feature("entrance", "2gis", "building_entrance", [_wkt_point(raw)])
                if feature:
                    features.append(feature)
    return features


# ---------- geometry for cutting a cached cell to the requested circle ----------

def _local(origin, coord):
    lat0 = math.radians(origin[0])
    return ((coord[0] - origin[1]) * 111_320 * math.cos(lat0), (coord[1] - origin[0]) * 110_540)


def distance_to_feature_m(center, feature):
    coords = feature["geometry"]["coordinates"]
    if feature["geometry"]["type"] == "Point":
        return dgis.distance_m(center, (coords[1], coords[0]))
    best = math.inf
    points = [_local(center, c) for c in coords]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0 if length2 == 0 else max(0, min(1, -(ax * dx + ay * dy) / length2))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def cell_of(lat, lon):
    # round() first: 43.238 / 0.001 is 43237.999… in floating point.
    return math.floor(round(lat / CELL_DEG, 6)), math.floor(round(lon / CELL_DEG, 6))


def nearby(center, radius, transport=None):
    """Features within `radius` of `center` from the cached cell (fetched once
    per cell with radius + half the cell diagonal)."""
    row, col = cell_of(*center)
    key = f"mobile_api:zones:v1:{row}:{col}:{radius}"
    cached = cache.get(key)
    hit = cached is not None
    if not hit:
        lat, lon = (row + 0.5) * CELL_DEG, (col + 0.5) * CELL_DEG
        fetch_radius = radius + CELL_HALF_DIAGONAL_M
        features, sources = [], {}
        for name, fetch, enabled in (("osm", fetch_osm, bool(settings.OVERPASS_URL)),
                                     ("2gis", fetch_dgis, dgis.configured())):
            if not enabled:
                sources[name] = {"ok": False, "error": "not_configured"}
                continue
            try:
                found = fetch(lat, lon, fetch_radius, transport)
            except ZonesError as exc:
                sources[name] = {"ok": False, "error": exc.code}
                continue
            features.extend(found)
            sources[name] = {"ok": True, "count": len(found)}
        if not any(source["ok"] for source in sources.values()):
            errors = [source["error"] for source in sources.values()]
            raise ZonesError(503 if all(e == "not_configured" for e in errors) else 502,
                             "not_configured" if all(e == "not_configured" for e in errors) else "upstream_error")
        cached = {"features": features, "sources": sources}
        # A partial answer (one source failed) is kept briefly so it is retried soon.
        complete = all(source["ok"] or source["error"] == "not_configured" for source in sources.values())
        cache.set(key, cached, settings.ZONES_CACHE_SECONDS if complete else 30)
    features = [f for f in cached["features"] if distance_to_feature_m(center, f) <= radius][:MAX_FEATURES]
    return {"type": "FeatureCollection", "features": features, "sources": cached["sources"],
            "center": {"lat": center[0], "lon": center[1]}, "radius_m": radius, "cached": hit}
