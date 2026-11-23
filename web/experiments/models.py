import uuid
from django.conf import settings
from django.db import models
from analyses.models import ModelType


class Experiment(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        ACTIVE = "active", "В работе"
        COMPLETED = "completed", "Завершён"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField("Название", max_length=160)
    description = models.TextField("Описание", blank=True, max_length=5000)
    model_type = models.CharField("Модель", max_length=8, choices=ModelType.choices)
    question = models.CharField("Вопрос для VLM", max_length=500, default="Опиши, что видно на снимке, на русском языке.")
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.DRAFT)
    analyses = models.ManyToManyField("analyses.Analysis", through="ExperimentAnalysis", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.title


class ExperimentAnalysis(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE)
    analysis = models.ForeignKey("analyses.Analysis", on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["experiment", "analysis"], name="unique_experiment_analysis")]
