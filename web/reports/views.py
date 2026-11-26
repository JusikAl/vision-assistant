from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.vary import vary_on_headers
from core.models import audit
from core.http import partial_request
from .access import visible_sessions
from .forms import ReportImportForm
from .importer import import_report
from .queries import filter_context, filtered


@login_required
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def index(request):
    scope = visible_sessions(request.user)
    if request.GET.get("mine") == "1":
        scope = scope.filter(owner=request.user)
    qs, form = filtered(scope.only("id", "source_id", "schema_version", "tested_at", "imported_at", "device_model", "android_version", "app_version", "mode", "frames", "active_detection_ms"), request.GET)
    params = request.GET.copy()
    params.pop("page", None)
    context = {"form": form, "page_obj": Paginator(qs, 20).get_page(request.GET.get("page")), "query_string": params.urlencode(), "title": "Тестовые сессии и отчёты"}
    context.update(filter_context(form, request.GET, sessions=True))
    context["filter_target"] = "#sessions-region"
    template = "reports/partials/page.html" if partial_request(request) else "reports/index.html"
    return render(request, template, context)


@login_required
@permission_required("reports.add_testreport", raise_exception=True)
def upload(request):
    form = ReportImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            report = import_report(form.cleaned_data["report"], request.user)
        except ValidationError as error:
            form.add_error("report", error)
        except DatabaseError:
            form.add_error(None, "Не удалось сохранить отчёт. Повторите позже. Импорт выполняется атомарно.")
        else:
            messages.success(request, "Отчёт проверен и импортирован. Сохранены только разрешённые технические поля.")
            if request.headers.get("HX-Request") == "true":
                response = render(request, "reports/partials/imported.html", {"report": report})
                return response
            return redirect("reports:detail", pk=report.pk)
    return render(request, "reports/upload.html", {"form": form})


@login_required
def detail(request, pk):
    session = get_object_or_404(visible_sessions(request.user).select_related("report"), report__pk=pk)
    return render(request, "reports/detail.html", {"session": session, "report": session.report, "metric_rows": session.metrics.items()})


@login_required
def session_detail(request, pk):
    session = get_object_or_404(visible_sessions(request.user).select_related("report"), pk=pk)
    return render(request, "reports/detail.html", {"session": session, "report": session.report, "metric_rows": session.metrics.items()})


@login_required
def download(request, pk):
    session = get_object_or_404(visible_sessions(request.user).select_related("report"), report__pk=pk)
    response = JsonResponse(session.report.payload, json_dumps_params={"ensure_ascii": False, "indent": 2})
    response["Content-Disposition"] = 'attachment; filename="navisense-report.json"'
    return response


@login_required
def delete(request, pk):
    # A developer's read permission does not authorize deleting another user's report.
    session = get_object_or_404(visible_sessions(request.user), report__pk=pk, owner=request.user)
    if request.method == "POST":
        with transaction.atomic():
            audit(request.user, "report.delete", session)
            session.delete()
        messages.success(request, "Отчёт и его статистика удалены.")
        return redirect("reports:index")
    return render(request, "platform/confirm_delete.html", {"title": "Удалить технический отчёт", "object": session})
