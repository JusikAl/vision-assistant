from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path
from accounts import views as accounts
from analyses import views as analyses
from experiments import views as experiments
from dashboard import views as dashboard
from analytics import views as analytics
from core import views as core

urlpatterns = [
    path("", core.landing, name="landing"),
    path("public/<uuid:pk>/", core.public_result, name="public_result"),
    path("accounts/register/", accounts.register, name="register"),
    path("accounts/login/", accounts.EmailLoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("profile/", accounts.profile, name="profile"),
    path("profile/password/", auth_views.PasswordChangeView.as_view(template_name="core/form.html", success_url="/profile/", extra_context={"title": "Смена пароля"}), name="password_change"),
    path("dashboard/", dashboard.index, name="dashboard"),
    path("services/status/", dashboard.service_status, name="service_status"),
    path("demo/", analyses.demo, name="demo"),
    path("images/<uuid:pk>/", analyses.image_detail, name="image_detail"),
    path("images/<uuid:pk>/file/", analyses.image_file, name="image_file"),
    path("images/<uuid:pk>/edit/", analyses.image_edit, name="image_edit"),
    path("images/<uuid:pk>/delete/", analyses.image_delete, name="image_delete"),
    path("images/<uuid:pk>/analyze/", analyses.analyze, name="analyze"),
    path("history/", analyses.history, name="history"),
    path("analyses/<uuid:pk>/", analyses.analysis_detail, name="analysis_detail"),
    path("analyses/<uuid:pk>/edit/", analyses.analysis_edit, name="analysis_edit"),
    path("analyses/<uuid:pk>/delete/", analyses.analysis_delete, name="analysis_delete"),
    path("analyses/<uuid:pk>/repeat/", analyses.analysis_repeat, name="analysis_repeat"),
    path("experiments/", experiments.index, name="experiments"),
    path("experiments/new/", experiments.edit, name="experiment_create"),
    path("experiments/<uuid:pk>/", experiments.detail, name="experiment_detail"),
    path("experiments/<uuid:pk>/edit/", experiments.edit, name="experiment_edit"),
    path("experiments/<uuid:pk>/delete/", experiments.delete, name="experiment_delete"),
    path("analytics/", analytics.index, name="analytics"),
    path("operations/", core.operations, name="operations"),
    path("admin/", admin.site.urls),
]
admin.site.site_header = "AI Navigation · Администрирование"
admin.site.site_title = "AI Navigation"
admin.site.index_title = "Управление платформой"
