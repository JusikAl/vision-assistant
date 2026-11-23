from datetime import timedelta
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from analyses.models import Analysis, Detection, UploadedImage
from core.permissions import owned
from experiments.models import Experiment


def statistics(user, personal=False):
    analyses = Analysis.objects.filter(user=user) if personal else owned(Analysis.objects.all(), user)
    stats = analyses.aggregate(total=Count("id"),
                               yolo=Count("id", filter=Q(model_type="yolo")),
                               vlm=Count("id", filter=Q(model_type="vlm")),
                               success=Count("id", filter=Q(status="success")),
                               failed=Count("id", filter=Q(status="failed")),
                               avg_ms=Avg("processing_ms", filter=Q(status="success")))
    stats["images"] = (UploadedImage.objects.filter(user=user) if personal else owned(UploadedImage.objects.all(), user)).count()
    stats["experiments"] = (Experiment.objects.filter(owner=user) if personal else owned(Experiment.objects.all(), user, "owner")).count()
    stats["success_rate"] = round(100 * stats["success"] / stats["total"], 1) if stats["total"] else None
    return analyses, stats


def analytics_data(user):
    analyses, stats = statistics(user)
    classes = list(Detection.objects.filter(analysis__in=analyses, analysis__status="success")
                   .values("class_name").annotate(count=Count("id"), confidence=Avg("confidence"))
                   .order_by("-count", "class_name")[:10])
    highest = max((row["count"] for row in classes), default=1)
    for row in classes:
        row["percent"] = round(row["count"] / highest * 100)
    start = timezone.localdate() - timedelta(days=13)
    rows = analyses.filter(created_at__date__gte=start).annotate(day=TruncDate("created_at")).values("day").annotate(count=Count("id")).order_by("day")
    counts = {row["day"]: row["count"] for row in rows}
    daily = [{"day": start + timedelta(days=i), "count": counts.get(start + timedelta(days=i), 0)} for i in range(14)]
    high = max((row["count"] for row in daily), default=1) or 1
    for i, row in enumerate(daily):
        row["percent"] = round(row["count"] / high * 100)
        row["x"] = 12 + i * 44
        row["label_x"] = row["x"] + 13
        row["bar_height"] = round(row["percent"] * 1.4)
        row["bar_y"] = 160 - row["bar_height"]
    timings = analyses.filter(status="success").values("model_type").annotate(avg_ms=Avg("processing_ms"), count=Count("id")).order_by("model_type")
    comparison = owned(Experiment.objects.all(), user, "owner").annotate(
        result_count=Count("analyses"),
        success_count=Count("analyses", filter=Q(analyses__status="success")),
        failed_count=Count("analyses", filter=Q(analyses__status="failed")),
        avg_ms=Avg("analyses__processing_ms", filter=Q(analyses__status="success")),
    ).order_by("-updated_at", "pk")[:20]
    return {"stats": stats, "classes": classes, "daily": daily, "timings": timings, "comparison": comparison}
