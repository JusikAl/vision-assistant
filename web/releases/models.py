from django.conf import settings
from django.core.validators import RegexValidator, URLValidator
from django.db import models
from django.db.models import Q


class AppRelease(models.Model):
    version_name = models.CharField("Версия", max_length=64)
    version_code = models.PositiveIntegerField("Код версии", unique=True)
    release_date = models.DateField("Дата выпуска")
    channel = models.CharField("Канал", max_length=8, choices=[("alpha", "Alpha"), ("beta", "Beta"), ("stable", "Stable")], default="beta")
    description = models.TextField("Описание", max_length=10000)
    new_features = models.TextField("Новые функции", max_length=10000, blank=True)
    bug_fixes = models.TextField("Исправления", max_length=10000, blank=True)
    known_issues = models.TextField("Известные ограничения", max_length=10000, blank=True)
    apk_url = models.URLField("Ссылка на APK", max_length=500, validators=[URLValidator(schemes=["https"])])
    apk_sha256 = models.CharField("SHA-256 APK", max_length=64, validators=[RegexValidator(r"^[a-fA-F0-9]{64}$", "Нужны 64 шестнадцатеричных символа.")])
    min_android = models.CharField("Минимальная версия Android", max_length=32)
    is_published = models.BooleanField("Опубликовано", default=False)
    is_active = models.BooleanField("Текущая версия для скачивания", default=False)

    class Meta:
        ordering = ["-release_date", "-version_code"]
        constraints = [models.UniqueConstraint(fields=["is_active"], condition=Q(is_active=True), name="one_active_app_release"),
                       models.CheckConstraint(condition=Q(is_active=False) | Q(is_published=True), name="active_release_is_published")]

    def __str__(self):
        return self.version_name


class BetaApplication(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "На рассмотрении"
        ACCEPTED = "accepted", "Принята"
        DECLINED = "declined", "Отклонена"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    device_model = models.CharField("Модель Android-устройства", max_length=120, blank=True)
    motivation = models.TextField("Как вы хотите помочь тестированию", max_length=2000)
    consent = models.BooleanField("Согласие на обработку данных заявки", default=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(consent=True), name="beta_application_requires_consent")]
