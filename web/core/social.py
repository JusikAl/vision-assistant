from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import AuditLog


def lock_and_limit(user):
    """Call inside atomic(): serialize per-user writes and keep an auditable rate limit."""
    from accounts.models import User
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Social rate limiting requires a transaction")
    User.objects.select_for_update().get(pk=user.pk)
    count = AuditLog.objects.filter(actor=user, action__startswith="social.",
                                    created_at__gte=timezone.now() - timedelta(hours=1)).count()
    if count >= settings.SOCIAL_ACTIONS_PER_HOUR:
        raise ValidationError("Лимит действий за час достигнут. Повторите позже.")
