"""2GIS Places API 3.0 and Routing API 7.0.0 on behalf of the app.

The key stays on the server. Requests are rebuilt from validated numbers and a
short query, so the app cannot use the key for anything else.
Docs: https://docs.2gis.com/en/api/search/places/overview
      https://docs.2gis.com/en/api/navigation/routing/overview
"""
import json
import math

import httpx
from django.conf import settings

PLACES_URL = "https://catalog.api.2gis.com/3.0/items"
ROUTING_URL = "https://routing.api.2gis.com/routing/7.0.0/global"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ROUTE_METERS = 20_000


class MapsError(Exception):
    def __init__(self, status, code):
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


def configured():
    return bool(settings.DGIS_API_KEY)


def point(data):
    """{"lat": .., "lon": ..} -> (lat, lon) or ValueError."""
    if not isinstance(data, dict):
        raise ValueError("point")
    lat, lon = data.get("lat"), data.get("lon")
    for value in (lat, lon):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("point")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("point")
    return float(lat), float(lon)


def distance_m(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def _send(request, transport):
    if not configured():
        raise MapsError(503, "not_configured")
    try:
        with httpx.Client(transport=transport, timeout=httpx.Timeout(10, connect=5),
                          trust_env=False, follow_redirects=False) as client:
            response = client.send(request, stream=True)
            try:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise MapsError(502, "oversized")
                status = response.status_code
            finally:
                response.close()
    except httpx.TimeoutException as exc:
        raise MapsError(504, "timeout") from exc
    except httpx.HTTPError as exc:
        raise MapsError(502, "network") from exc
    if status in (401, 403):
        raise MapsError(503, "server_key_rejected")
    if status == 404:
        return {"meta": {"code": 404}}
    if status != 200:
        raise MapsError(502, "upstream_error")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError) as exc:
        raise MapsError(502, "bad_json") from exc
    if not isinstance(data, dict):
        raise MapsError(502, "bad_json")
    return data


def places(query, location, radius, transport=None):
    lat, lon = location
    request = httpx.Request("GET", PLACES_URL, params={
        "q": query, "location": f"{lon},{lat}", "point": f"{lon},{lat}", "radius": str(radius),
        "sort": "distance", "fields": "items.point,items.address", "page_size": "5",
        "locale": "ru_KZ", "key": settings.DGIS_API_KEY,
    })
    data = _send(request, transport)
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    raw_items = result.get("items") if isinstance(result.get("items"), list) else []
    items = []
    for raw in raw_items:
        if not isinstance(raw, dict) or not isinstance(raw.get("point"), dict):
            continue
        items.append({"name": str(raw.get("name") or "")[:200],
                      "address_name": str(raw.get("address_name") or "")[:300],
                      "point": {"lat": raw["point"].get("lat"), "lon": raw["point"].get("lon")}})
    # Only what the app speaks: names, addresses and coordinates.
    return {"meta": {"code": meta.get("code")}, "result": {"items": items[:5]}}


def route(start, end, transport=None):
    if distance_m(start, end) > MAX_ROUTE_METERS:
        raise MapsError(400, "too_far")
    request = httpx.Request("POST", ROUTING_URL, params={"key": settings.DGIS_API_KEY}, json={
        "points": [
            {"type": "walking", "lon": start[1], "lat": start[0], "start": True},
            {"type": "walking", "lon": end[1], "lat": end[0]},
        ],
        "transport": settings.DGIS_WALK_TRANSPORT,
        "output": "detailed",
        "locale": "ru",
    })
    return _send(request, transport)
