import uuid
from pathlib import Path
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class ModelType(models.TextChoices):
    YOLO = "yolo", "YOLO"
    VLM = "vlm", "Qwen3-VL"


def image_path(instance, filename):
    return f"private/{instance.user_id}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


class UploadedImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    image = models.ImageField(upload_to=image_path)
    filename = models.CharField(max_length=255)
    title = models.CharField("Название", max_length=160)
    file_size = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.title


class Analysis(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Выполняется"
        SUCCESS = "success", "Готово"
        FAILED = "failed", "Ошибка"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    image = models.ForeignKey(UploadedImage, on_delete=models.CASCADE, related_name="analyses")
    model_type = models.CharField("Модель", max_length=8, choices=ModelType.choices)
    model_version = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RUNNING)
    processing_ms = models.FloatField(null=True, blank=True)
    image_width = models.PositiveIntegerField(null=True, blank=True)
    image_height = models.PositiveIntegerField(null=True, blank=True)
    question = models.CharField(max_length=500, blank=True)
    notes = models.TextField("Заметки исследователя", blank=True, max_length=5000)
    is_public = models.BooleanField("Публиковать результат", default=False)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "created_at"]), models.Index(fields=["user", "model_type"])]

    def __str__(self):
        return f"{self.get_model_type_display()} · {self.image.title}"


class Detection(models.Model):
    """xyxy coordinates in pixels relative to Analysis.image_width/height, origin top left."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="detections")
    class_name = models.CharField(max_length=120)
    confidence = models.FloatField(validators=[MinValueValidator(0), MaxValueValidator(1)])
    x1 = models.FloatField()
    y1 = models.FloatField()
    x2 = models.FloatField()
    y2 = models.FloatField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(confidence__gte=0, confidence__lte=1), name="detection_confidence_range"),
            models.CheckConstraint(condition=models.Q(x1__gte=0, y1__gte=0, x2__gt=models.F("x1"), y2__gt=models.F("y1")), name="detection_ordered_bbox"),
        ]


class VLMResult(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    analysis = models.OneToOneField(Analysis, on_delete=models.CASCADE, related_name="vlm_result")
    description = models.TextField()
    processing_ms = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)
