"""JSON API for the mobile app (device-key auth) and device-key management.

Every app request is authenticated with `Authorization: Bearer navi_...`,
counted against per-user limits and recorded without content (ApiCall).
"""
import io
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from PIL import Image, UnidentifiedImageError

from core.models import audit
from . import claude, dgis, zones as map_zones
from .models import TOKEN_PREFIX, ApiCall, DeviceToken, token_digest

log = logging.getLogger(__name__)
Kind = ApiCall.Kind


def error(status, code, **headers):
    response = JsonResponse({"error": code}, status=status)
    for name, value in headers.items():
        response[name.replace("_", "-")] = value
    return response


def authenticate(request):
    """The active DeviceToken of an allowed user, or an error response."""
    scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
    raw = raw.strip()
    if scheme.lower() != "bearer" or not raw.startswith(TOKEN_PREFIX) or len(raw) > 100:
        return error(401, "invalid_token")
    token = (DeviceToken.objects.select_related("user")
             .filter(digest=token_digest(raw), revoked_at__isnull=True).first())
    if token is None or not token.user.is_active:
        return error(401, "invalid_token")
    if not token.user.has_perm("mobile_api.use_cloud"):
        return error(403, "not_allowed")
    return token


def limits(kind):
    if kind == Kind.DESCRIBE:
        return settings.CLOUD_VLM_PER_MINUTE, settings.CLOUD_VLM_PER_DAY
    if kind == Kind.ZONES:
        return settings.ZONES_PER_MINUTE, settings.ZONES_PER_DAY
    return settings.MAPS_PER_MINUTE, settings.MAPS_PER_DAY


def reserve(token, kind):
    """Records the call if the user is within limits; None when limited.
    Serialized per user so parallel requests cannot overrun the limit."""
    per_minute, per_day = limits(kind)
    now = timezone.now()
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=token.user_id)
        calls = ApiCall.objects.filter(token__user_id=token.user_id, kind=kind)
        if (calls.filter(created_at__gte=now - timedelta(minutes=1)).count() >= per_minute
                or calls.filter(created_at__gte=now - timedelta(days=1)).count() >= per_day):
            return None
        DeviceToken.objects.filter(pk=token.pk).update(last_used_at=now)
        return ApiCall.objects.create(token=token, kind=kind)


def finish(call, response):
    ApiCall.objects.filter(pk=call.pk).update(status=response.status_code)
    return response


def guarded(kind):
    """Auth + limit wrapper; the view receives (request, call)."""
    def decorate(view):
        @csrf_exempt  # Bearer-key API: no cookies, no session.
        @require_POST
        @never_cache
        def wrapper(request):
            token = authenticate(request)
            if isinstance(token, JsonResponse):
                return token
            call = reserve(token, kind)
            if call is None:
                return error(429, "rate_limited", Retry_After="60")
            return finish(call, view(request, call))
        wrapper.__name__ = view.__name__
        return wrapper
    return decorate


@csrf_exempt
@require_GET
@never_cache
def status(request):
    """Lets the app check its key and which cloud features the server offers."""
    token = authenticate(request)
    if isinstance(token, JsonResponse):
        return token
    return JsonResponse({"status": "ok", "cloud_description": claude.configured(), "maps": dgis.configured(),
                         "zones": bool(settings.OVERPASS_URL) or dgis.configured()})


def checked_jpeg(upload):
    if upload is None or upload.size > settings.MOBILE_IMAGE_MAX_BYTES:
        raise ValueError("size")
    data = upload.read(settings.MOBILE_IMAGE_MAX_BYTES + 1)
    if not data or len(data) > settings.MOBILE_IMAGE_MAX_BYTES:
        raise ValueError("size")
    with Image.open(io.BytesIO(data)) as image:
        if image.format != "JPEG" or image.width * image.height > 16_000_000:
            raise ValueError("format")
        image.verify()
    return data


@guarded(Kind.DESCRIBE)
def describe(request, call):
    task = request.POST.get("task", "describe")
    if task not in claude.TASKS or len(request.FILES.getlist("image")) != 1:
        return error(400, "bad_request")
    try:
        jpeg = checked_jpeg(request.FILES.get("image"))
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        return error(400, "invalid_image")
    try:
        objects = claude.parse_objects(request.POST.get("objects", "")) if task == "describe" else []
        result = claude.describe(jpeg, task, objects)
    except claude.CloudError as exc:
        log.warning("Cloud description failed for call %s: %s", call.pk, exc.code)
        return error(exc.status, exc.code)
    return JsonResponse({"status": "success", "provider": "claude", "task": task, **result})


def json_body(request):
    if len(request.body) > 4096:
        raise ValueError("size")
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError("object")
    return data


@guarded(Kind.PLACES)
def places(request, call):
    try:
        data = json_body(request)
        query = data.get("q")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 64:
            raise ValueError("q")
        location = dgis.point(data)
        radius = data.get("radius", 3000)
        if isinstance(radius, bool) or not isinstance(radius, int) or not 100 <= radius <= 10_000:
            raise ValueError("radius")
    except (ValueError, UnicodeError):
        return error(400, "bad_request")
    try:
        return JsonResponse(dgis.places(query.strip(), location, radius))
    except dgis.MapsError as exc:
        return error(exc.status, exc.code)


@guarded(Kind.ROUTE)
def route(request, call):
    try:
        data = json_body(request)
        start, end = dgis.point(data.get("from")), dgis.point(data.get("to"))
    except (ValueError, UnicodeError):
        return error(400, "bad_request")
    try:
        return JsonResponse(dgis.route(start, end))
    except dgis.MapsError as exc:
        return error(exc.status, exc.code)


@guarded(Kind.ZONES)
def zones(request, call):
    """Crossings, roads, stops and entrances within `radius` metres (10..200)."""
    try:
        data = json_body(request)
        center = dgis.point(data)
        radius = data.get("radius", 60)
        if isinstance(radius, bool) or not isinstance(radius, int) or not 10 <= radius <= 200:
            raise ValueError("radius")
    except (ValueError, UnicodeError):
        return error(400, "bad_request")
    try:
        return JsonResponse(map_zones.nearby(center, radius))
    except map_zones.ZonesError as exc:
        log.warning("Zones failed for call %s: %s", call.pk, exc.code)
        return error(exc.status, exc.code)


# ---------- Device keys in the profile ----------

@login_required
@permission_required("mobile_api.use_cloud", raise_exception=True)
@require_POST
def token_create(request):
    name = " ".join(request.POST.get("name", "").split())[:60] or "Телефон"
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if DeviceToken.objects.filter(user=request.user, revoked_at__isnull=True).count() >= DeviceToken.MAX_ACTIVE:
            messages.error(request, f"Не больше {DeviceToken.MAX_ACTIVE} действующих ключей. Отзовите ненужный.")
            return redirect("profile")
        token, raw = DeviceToken.issue(request.user, name)
        audit(request.user, "mobile.token.create", token)
    # Rendered, not redirected: the key is shown exactly once and never stored.
    return render(request, "mobile_api/token_created.html", {"token": token, "raw": raw})


@login_required
@require_POST
def token_revoke(request, pk):
    token = get_object_or_404(DeviceToken, pk=pk, user=request.user, revoked_at__isnull=True)
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at"])
    audit(request.user, "mobile.token.revoke", token)
    messages.success(request, f"Ключ «{token.name}» отозван.")
    return redirect("profile")
