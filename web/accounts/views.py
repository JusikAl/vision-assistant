from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from core.models import audit
from .forms import EmailAuthenticationForm, ProfileForm, RegistrationForm


class EmailLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = EmailAuthenticationForm


def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                audit(user, "register", user)
        except IntegrityError:
            form.add_error(None, "Email или имя пользователя уже заняты.")
        else:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("dashboard")
    return render(request, "accounts/register.html", {"form": form})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            audit(request.user, "profile.update", user)
        messages.success(request, "Профиль обновлён.")
        return redirect("profile")
    from community.models import Comment, Post
    from feedback.models import BugReport
    from reports.models import TestSession
    from mobile_api.models import DeviceToken
    return render(request, "accounts/profile.html", {"form": form,
        "device_tokens": DeviceToken.objects.filter(user=request.user, revoked_at__isnull=True)
                         if request.user.has_perm("mobile_api.use_cloud") else DeviceToken.objects.none(),
        "own_posts": Post.objects.filter(author=request.user).only("id", "title", "is_hidden")[:10],
        "own_comments": Comment.objects.filter(author=request.user).only("id", "post_id", "body").order_by("-created_at")[:10],
        "own_bugs": BugReport.objects.filter(author=request.user).only("id", "title", "status")[:10],
        "own_sessions": TestSession.objects.filter(owner=request.user).only("id", "app_version", "imported_at")[:10] if request.user.has_perm("reports.view_testreport") else TestSession.objects.none()})
