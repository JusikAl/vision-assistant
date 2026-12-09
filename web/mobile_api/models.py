"""Device keys of the mobile app and the calls made with them.

The phone never holds a Claude or 2GIS key: it holds a per-device key issued
here, which the site checks, rate-limits and can revoke. Only the SHA-256 of a
device key is stored; the key itself is shown once, when it is issued.
"""
import hashlib
import secrets
import uuid

from django.conf import settings
from django.db import models

TOKEN_PREFIX = "navi_"


def token_digest(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class DeviceToken(models.Model):
    MAX_ACTIVE = 5

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="device_tokens")
    name = models.CharField("Название устройства", max_length=60)
    prefix = models.CharField("Начало ключа", max_length=12, editable=False)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField("Последнее использование", null=True, blank=True)
    revoked_at = models.DateTimeField("Отозван", null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Ключ устройства"
        verbose_name_plural = "Ключи устройств"
        permissions = [("use_cloud", "Может пользоваться облачными функциями приложения")]

    def __str__(self):
        return f"{self.name} · {self.prefix}…"

    @property
    def active(self):
        return self.revoked_at is None

    @classmethod
    def issue(cls, user, name):
        """Returns (token, raw key). The raw key is not stored anywhere."""
        raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
        token = cls.objects.create(user=user, name=name, prefix=raw[:12], digest=token_digest(raw))
        return token, raw


class ApiCall(models.Model):
    """One request of the app: used for per-user limits and cost accounting.
    Never stores images, text, coordinates or answers."""

    class Kind(models.TextChoices):
        DESCRIBE = "describe", "Описание снимка"
        PLACES = "places", "Поиск мест"
        ROUTE = "route", "Маршрут"
        ZONES = "zones", "Зоны на карте"

    token = models.ForeignKey(DeviceToken, on_delete=models.CASCADE, related_name="calls")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.PositiveSmallIntegerField("HTTP-статус ответа", default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Запрос приложения"
        verbose_name_plural = "Запросы приложения"
        indexes = [models.Index(fields=["kind", "created_at"], name="mobile_call_kind_created")]
