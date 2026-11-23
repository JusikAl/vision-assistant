from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from analytics.queries import statistics
from services.ai_client import AIClient, AIError


@login_required
def index(request):
    analyses, stats = statistics(request.user)
    return render(request, "dashboard/index.html", {"stats": stats, "recent": analyses.select_related("image")[:6]})


@login_required
def service_status(request):
    try:
        health = AIClient().health()
        error = ""
    except AIError as exc:
        health, error = None, str(exc)
    return render(request, "dashboard/partials/status.html", {"health": health, "error": error})
