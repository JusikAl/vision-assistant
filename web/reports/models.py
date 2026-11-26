import uuid
from django.conf import settings
from django.db import models


class TestSession(models.Model):
    """One exported snapshot, not an inferred physical device or navigation session."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    schema_version = models.PositiveSmallIntegerField()
    source_id = models.CharField(max_length=120, blank=True)
    identity_hash = models.CharField(max_length=64, unique=True)
    tested_at = models.DateTimeField(null=True, blank=True, db_index=True)
    imported_at = models.DateTimeField(auto_now_add=True, db_index=True)
    device_model = models.CharField(max_length=120, blank=True, db_index=True)
    android_version = models.CharField(max_length=32, blank=True, db_index=True)
    app_version = models.CharField(max_length=64, blank=True, db_index=True)
    model_version = models.CharField(max_length=120, blank=True, db_index=True)
    mode = models.CharField(max_length=12, blank=True, choices=[("offline", "Offline"), ("connected", "Connected")])
    test_type = models.CharField(max_length=16, default="telemetry", choices=[("telemetry", "Телеметрия"), ("controlled", "Контролируемый тест")])
    duration_ms = models.FloatField(null=True, blank=True)
    active_detection_ms = models.FloatField(null=True, blank=True)
    frames = models.PositiveBigIntegerField(null=True, blank=True)
    detections = models.PositiveBigIntegerField(null=True, blank=True)
    error_count = models.PositiveIntegerField(null=True, blank=True)
    commands = models.PositiveIntegerField(null=True, blank=True)
    critical_alerts = models.PositiveIntegerField(null=True, blank=True)
    inference_sum_ms = models.FloatField(null=True, blank=True)
    inference_n = models.PositiveIntegerField(null=True, blank=True)
    # Numeric aggregate maps only, never raw audio, images, transcripts or exceptions.
    metrics = models.JSONField(default=dict)
    counters = models.JSONField(default=dict)
    class_counts = models.JSONField(default=dict)
    priority_counts = models.JSONField(default=dict)

    class Meta:
        ordering = ["-imported_at", "id"]
        permissions = [("view_analytics", "Просмотр закрытой AI Analytics"), ("view_all_reports", "Просмотр всех технических отчётов")]
        indexes = [models.Index(fields=["owner", "imported_at"]), models.Index(fields=["schema_version", "test_type", "mode"])]
        constraints = [models.CheckConstraint(condition=models.Q(schema_version__in=[1, 2]), name="report_supported_schema"),
                       models.CheckConstraint(condition=models.Q(duration_ms__gte=0, active_detection_ms__gte=0, inference_sum_ms__gte=0), name="session_nonnegative_timings"),
                       models.CheckConstraint(condition=models.Q(active_detection_ms__lte=models.F("duration_ms")), name="session_active_within_duration")]

    @property
    def fps(self):
        if self.frames is not None and self.active_detection_ms:
            return self.frames * 1000 / self.active_detection_ms
        return None

    def __str__(self):
        return f"{self.app_version or 'NaviSense'} · {self.pk}"


class TestReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.OneToOneField(TestSession, on_delete=models.CASCADE, related_name="report")
    content_hash = models.CharField(max_length=64, unique=True)
    payload = models.JSONField()
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-imported_at"]

    def __str__(self):
        return str(self.pk)


class SessionMetric(models.Model):
    """One aggregate per metric/session; percentiles are never averaged across sessions."""
    session = models.ForeignKey(TestSession, on_delete=models.CASCADE, related_name="metric_summaries")
    name = models.CharField(max_length=64)
    n = models.PositiveIntegerField()
    total = models.FloatField(null=True, blank=True)
    p50 = models.FloatField(null=True, blank=True)
    p95 = models.FloatField(null=True, blank=True)
    p99 = models.FloatField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "name"], name="one_session_metric"),
                       models.CheckConstraint(condition=models.Q(total__gte=0, p50__gte=0, p95__gte=0, p99__gte=0), name="session_metric_nonnegative"),
                       models.CheckConstraint(condition=models.Q(p50__lte=models.F("p95")), name="session_metric_ordered_percentiles")]


class ClassCount(models.Model):
    session = models.ForeignKey(TestSession, on_delete=models.CASCADE, related_name="object_counts")
    name = models.CharField(max_length=64)
    count = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "name"], name="one_session_class_count")]


class PriorityCount(models.Model):
    session = models.ForeignKey(TestSession, on_delete=models.CASCADE, related_name="alert_counts")
    name = models.CharField(max_length=2)
    count = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "name"], name="one_session_priority_count")]
