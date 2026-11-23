from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from core.models import audit
from .forms import EmailAuthenticationForm, ProfileForm, RegistrationForm
from analytics.queries import statistics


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
    _, stats = statistics(request.user, personal=True)
    return render(request, "accounts/profile.html", {"form": form, "stats": stats})
