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


def project(request):
    from .navigation import navigation
    return {**navigation(request), "platform_admin": is_admin(request.user),
            "repository_url": settings.PROJECT_REPOSITORY_URL,
            "contact_email": settings.PROJECT_CONTACT_EMAIL,
            "donationalerts_url": donationalerts_url(),
            "freedompay_enabled": freedompay_configured(),
            "freedompay_testing": settings.FREEDOMPAY_TESTING_MODE,
            "donation_min": settings.DONATION_MIN_KZT, "donation_max": settings.DONATION_MAX_KZT}
