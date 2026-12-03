from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from accounts import views as accounts
from analyses import views as analyses
from experiments import views as experiments
from dashboard import views as dashboard
from analytics import views as analytics
from analytics import telemetry
from analytics import extended
from analytics import exporting
from reports import views as reports
from releases import views as releases
from core import views as core

urlpatterns = [
    path("", core.landing, name="landing"),
    path("support/", core.support, name="support"),
    path("support/donate/", include("donations.urls")),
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
    path("analytics/", telemetry.overview, name="analytics"),
    path("analytics/yolo/", telemetry.overview, {"section": "yolo"}, name="yolo_analytics"),
    path("analytics/devices/", telemetry.overview, {"section": "devices"}, name="device_analytics"),
    path("analytics/data/", telemetry.data, name="telemetry_data"),
    path("analytics/depth/", extended.component, {"section": "depth"}, name="depth_analytics"),
    path("analytics/safety/", extended.component, {"section": "safety"}, name="safety_analytics"),
    path("analytics/scene/", extended.component, {"section": "scene"}, name="scene_analytics"),
    path("analytics/tts/", extended.component, {"section": "tts"}, name="tts_analytics"),
    path("analytics/wake-word/", extended.component, {"section": "wake-word"}, name="wake_word_analytics"),
    path("analytics/asr/", extended.component, {"section": "asr"}, name="asr_analytics"),
    path("analytics/vlm/", extended.component, {"section": "vlm"}, name="vlm_analytics"),
    path("analytics/versions/", extended.version_comparison, name="version_comparison"),
    path("analytics/export/", exporting.index, name="analytics_export"),
    path("analytics/sessions/", reports.index, name="test_sessions"),
    path("analytics/sessions/<uuid:pk>/", reports.session_detail, name="test_session_detail"),
    path("analytics/images/", analytics.index, name="image_analytics"),
    path("reports/", include("reports.urls")),
    path("community/", include("community.urls")),
    path("", include("feedback.urls")),
    path("releases/", include("releases.urls")),
    path("beta/", releases.beta, name="beta"),
    path("beta/apply/", releases.apply, name="beta_apply"),
    path("download/", releases.download, name="download"),
    path("operations/", core.operations, name="operations"),
    path("", include("mobile_api.urls")),
    path("admin/", admin.site.urls),
]
admin.site.site_header = "AI Navigation · Администрирование"
admin.site.site_title = "AI Navigation"
admin.site.index_title = "Управление платформой"

handler400 = "core.errors.bad_request"
handler403 = "core.errors.forbidden"
handler404 = "core.errors.not_found"
handler500 = "core.errors.server_error"
