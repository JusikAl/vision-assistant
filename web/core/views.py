from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from analyses.models import Analysis
from analytics.queries import statistics
from .csp import allow_payment_redirect
from .models import AuditLog
from .permissions import is_admin


@allow_payment_redirect
def landing(request):
    from community.models import Post
    from django.db.models import Count, Q
    from releases.views import published
    results = Analysis.objects.filter(is_public=True, status="success").select_related("vlm_result").order_by("-created_at")[:6]
    posts = (Post.objects.filter(is_hidden=False).select_related("author", "author__profile")
             .annotate(comment_count=Count("comments", filter=Q(comments__is_hidden=False), distinct=True), reaction_count=Count("reactions", distinct=True))[:3])
    return render(request, "core/landing.html", {"public_results": results, "latest_posts": posts,
                  "active_release": published().filter(is_active=True).first()})


@allow_payment_redirect
def support(request):
    return render(request, "core/support.html")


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
