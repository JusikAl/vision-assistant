from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from core.models import audit
from core.social import lock_and_limit
from .forms import BetaApplicationForm
from .models import AppRelease, BetaApplication


def published():
    return AppRelease.objects.filter(is_published=True, release_date__lte=timezone.localdate())


def index(request):
    return render(request, "releases/index.html", {"page_obj": Paginator(published(), 15).get_page(request.GET.get("page")), "active_release": published().filter(is_active=True).first()})


def detail(request, pk):
    return render(request, "releases/detail.html", {"release": get_object_or_404(published(), pk=pk)})


def beta(request):
    application = BetaApplication.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    return render(request, "releases/beta.html", {"active_release": published().filter(is_active=True).first(), "application": application})


def download(request):
    # Render release details and checksum before following a vetted HTTPS link.
    release = published().filter(is_active=True).first()
    if release:
        return redirect("releases:detail", pk=release.pk)
    return render(request, "releases/download.html")


@login_required
@permission_required("releases.add_betaapplication", raise_exception=True)
def apply(request):
    application = BetaApplication.objects.filter(user=request.user).first()
    if application:
        return redirect("beta")
    form = BetaApplicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                if not BetaApplication.objects.filter(user=request.user).exists():
                    application = form.save(commit=False)
                    application.user = request.user
                    application.save()
                    audit(request.user, "social.beta.apply", application)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Заявка отправлена. Доступ Tester выдаётся после рассмотрения.")
            return redirect("beta")
    return render(request, "platform/form.html", {"form": form, "title": "Участие в бета-тестировании"})
