from django.conf import settings
from django.db import models


class BugReport(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Открыто"
        REVIEW = "review", "На рассмотрении"
        PROGRESS = "progress", "В работе"
        RESOLVED = "resolved", "Решено"
        CLOSED = "closed", "Закрыто"

    class Priority(models.TextChoices):
        LOW = "low", "Низкий"
        MEDIUM = "medium", "Средний"
        HIGH = "high", "Высокий"
        CRITICAL = "critical", "Критический"

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField("Заголовок", max_length=160)
    description = models.TextField("Описание", max_length=10000)
    category = models.CharField("Компонент", max_length=20, choices=[("yolo", "YOLO"), ("voice", "Голос"), ("safety", "Safety"), ("tts", "TTS"), ("vlm", "VLM"), ("web", "Веб-сайт"), ("other", "Другое")], default="other")
    steps = models.TextField("Шаги воспроизведения", max_length=5000, blank=True)
    expected = models.TextField("Ожидаемый результат", max_length=3000, blank=True)
    actual = models.TextField("Фактический результат", max_length=3000, blank=True)
    app_version = models.CharField("Версия приложения", max_length=64, blank=True)
    android_version = models.CharField("Версия Android", max_length=32, blank=True)
    device_model = models.CharField("Модель смартфона", max_length=120, blank=True)
    priority = models.CharField("Приоритет", max_length=12, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.OPEN)
    is_private = models.BooleanField("Приватное обращение", default=True, help_text="Техническая сессия всегда остаётся приватной.")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_bugs", verbose_name="Ответственный разработчик")
    session = models.ForeignKey("reports.TestSession", null=True, blank=True, on_delete=models.SET_NULL, verbose_name="Техническая сессия")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        permissions = [("manage_bugreport", "Управление обращениями")]
        indexes = [models.Index(fields=["is_private", "status", "created_at"])]

    def __str__(self):
        return self.title


class BugStatusHistory(models.Model):
    bug = models.ForeignKey(BugReport, on_delete=models.CASCADE, related_name="history")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    old_status = models.CharField(max_length=12, blank=True)
    new_status = models.CharField(max_length=12, choices=BugReport.Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]


class BugComment(models.Model):
    bug = models.ForeignKey(BugReport, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.TextField("Комментарий разработчика", max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]


class FeatureRequest(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Предложено"
        REVIEW = "review", "На рассмотрении"
        PLANNED = "planned", "Запланировано"
        DEVELOPMENT = "development", "В разработке"
        IMPLEMENTED = "implemented", "Реализовано"
        REJECTED = "rejected", "Отклонено"

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField("Заголовок", max_length=160)
    description = models.TextField("Описание функции", max_length=10000)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.SUBMITTED)
    official_response = models.TextField("Официальный ответ", max_length=5000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        permissions = [("manage_featurerequest", "Управление предложениями")]

    def __str__(self):
        return self.title


class FeatureVote(models.Model):
    feature = models.ForeignKey(FeatureRequest, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["feature", "user"], name="one_feature_vote_per_user")]


class FeatureComment(models.Model):
    feature = models.ForeignKey(FeatureRequest, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.TextField("Комментарий", max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
