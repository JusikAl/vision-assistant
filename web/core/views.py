from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from analyses.models import Analysis
from analytics.queries import statistics
from .models import AuditLog
from .permissions import is_admin


def landing(request):
    results = Analysis.objects.filter(is_public=True, status="success").select_related("vlm_result").order_by("-created_at")[:6]
    return render(request, "core/landing.html", {"public_results": results})


def public_result(request, pk):
    analysis = get_object_or_404(Analysis.objects.select_related("vlm_result").prefetch_related("detections"),
                               pk=pk, is_public=True, status="success")
    return render(request, "core/public_result.html", {"analysis": analysis})


@login_required
def operations(request):
    if not is_admin(request.user):
        raise PermissionDenied
    _, stats = statistics(request.user)
    return render(request, "core/operations.html", {"stats": stats, "logs": AuditLog.objects.select_related("actor")[:50]})
