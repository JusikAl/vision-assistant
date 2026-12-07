import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from core.permissions import is_admin
from donations.freedompay import is_configured as freedompay_configured


def donationalerts_url():
    """Only configured HTTPS profile links; never fall back to another account."""
    value = settings.DONATIONALERTS_URL.strip()
    try:
        URLValidator(schemes=["https"])(value)
        url = urlsplit(value)
        if (url.hostname not in {"donationalerts.com", "www.donationalerts.com"}
                or url.username or url.password or url.port not in {None, 443}
                or url.query or url.fragment
                or url.path.rstrip("/").rsplit("/", 1)[-1] in {".", ".."}
                or not re.fullmatch(r"/r/[A-Za-z0-9_.-]+/?", url.path)):
            return ""
    except (ValidationError, ValueError):
        return ""
    return value


def kaspi_transfer():
    """Phone and name for a direct Kaspi transfer, or None.

    Kazakhstan numbers only (+7 7XX ...), written as +77071234567, 87071234567,
    7071234567, with spaces, dashes or brackets. The recipient name is
    required: Kaspi shows it before sending, and the donor checks it."""
    digits = re.sub(r"[\s()-]", "", settings.KASPI_TRANSFER_PHONE)
    match = re.fullmatch(r"(?:\+7|8|7)?(7\d{9})", digits)
    name = " ".join(settings.KASPI_TRANSFER_NAME.split())[:40]
    if not match or not name:
        return None
    n = match[1]
    return {"phone": f"+7 {n[:3]} {n[3:6]} {n[6:8]} {n[8:]}", "copy": "+7" + n, "name": name}


def project(request):
    from .navigation import navigation
    return {**navigation(request), "platform_admin": is_admin(request.user),
            "repository_url": settings.PROJECT_REPOSITORY_URL,
            "contact_email": settings.PROJECT_CONTACT_EMAIL,
            "donationalerts_url": donationalerts_url(),
            "kaspi_transfer": kaspi_transfer(),
            "freedompay_enabled": freedompay_configured(),
            "freedompay_testing": settings.FREEDOMPAY_TESTING_MODE,
            "donation_demo": settings.DONATION_DEMO_MODE,
            "donation_min": settings.DONATION_MIN_KZT, "donation_max": settings.DONATION_MAX_KZT}
