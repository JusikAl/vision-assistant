from django.conf import settings
from core.permissions import is_admin


def project(request):
    return {"platform_admin": is_admin(request.user),
            "repository_url": settings.PROJECT_REPOSITORY_URL,
            "contact_email": settings.PROJECT_CONTACT_EMAIL}
