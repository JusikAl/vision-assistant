from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from analyses.models import Analysis, Detection, ModelType, VLMResult
from core.models import AuditLog, audit
from experiments.models import ExperimentAnalysis
from .ai_client import AIClient, AIError

class RateLimited(Exception):
    pass


def run_analysis(*, actor, image, model_type, question="", experiment=None):
    models = list(ModelType.values) if model_type == "both" else [model_type]
    if any(model not in ModelType.values for model in models):
        raise ValueError("Invalid model type")
    if experiment and experiment.owner_id != image.user_id:
        raise ValueError("Experiment and image must have the same owner")
    question = question or (experiment.question if experiment else "Опиши, что видно на снимке, на русском языке.")
    # Serialize quota reservations per user across all Django workers; no network I/O in this transaction.
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=actor.pk)
        count = AuditLog.objects.filter(actor=actor, action="ai.request",
                                        created_at__gte=timezone.now() - timedelta(minutes=1)).count()
        if count + len(models) > settings.AI_REQUESTS_PER_MINUTE:
            raise RateLimited("Лимит AI-запросов исчерпан. Подождите одну минуту.")
        analyses = []
        for model in models:
            analysis = Analysis.objects.create(user=image.user, image=image, model_type=model, question=question)
            audit(actor, "ai.request", analysis)
            if experiment and experiment.model_type == model:
                ExperimentAnalysis.objects.create(experiment=experiment, analysis=analysis)
            analyses.append(analysis)
    client = AIClient()
    for analysis in analyses:
        try:
            with image.image.open("rb") as stream:
                data = stream.read()
            result = (client.detect(data, "image/png" if image.image.name.endswith(".png") else "image/jpeg")
                      if analysis.model_type == ModelType.YOLO else client.describe(data, question, analysis.id))
            with transaction.atomic():
                if analysis.model_type == ModelType.YOLO:
                    Detection.objects.bulk_create([Detection(analysis=analysis, **item) for item in result["detections"]])
                else:
                    VLMResult.objects.create(analysis=analysis, description=result["description"], processing_ms=result["processing_ms"])
                analysis.image_width, analysis.image_height = result["width"], result["height"]
                analysis.processing_ms = result["processing_ms"]
                analysis.model_version = result["model"]
                analysis.status = Analysis.Status.SUCCESS
                analysis.save()
                audit(actor, "ai.success", analysis)
        except (AIError, OSError) as exc:
            analysis.status = Analysis.Status.FAILED
            analysis.error = str(exc) if isinstance(exc, AIError) else "Исходное изображение недоступно в хранилище."
            analysis.save(update_fields=["status", "error"])
            audit(actor, "ai.failed", analysis)
    return analyses
