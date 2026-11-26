"""Bounded, permission-scoped analytical exports. Source payloads are never serialized."""
import csv
import io
import json
from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError, connection, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.vary import vary_on_headers
from reports.access import visible_sessions
from reports.forms import SessionFilterForm
from django.db.models import Sum
from reports.models import ClassCount
from reports.queries import filter_context, filtered
from .engine import event_counts, metric_rows, priority_counts, session_summaries, trial_commands, value_state
from .extended import section_links, version_selection
from .forms import ExportForm
from .registry import LIMITATIONS, METRICS, SECTIONS
from .telemetry import device_rows, statistics
from .versions import compare, selected_scope

CSV_COLUMNS = ("export_version", "section", "generated_at", "source", "filters", "schema", "key", "label", "value", "unit", "definition",
               "samples", "mean_samples", "report_count", "state", "minimum", "maximum", "p50", "p95", "p99",
               "baseline", "candidate", "base_value", "candidate_value", "base_n", "candidate_n", "absolute_change", "relative_change",
               "conditions", "comparable", "change", "warnings", "session_id", "tested_at", "device_model", "android_version", "app_version", "model_version", "mode", "test_type",
               "frames", "active_detection_ms", "duration_ms", "detections", "error_count", "limitations")


def csv_cell(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False, allow_nan=False)
    if isinstance(value, str) and (value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


def bounded_scope(qs):
    limit = settings.ANALYTICS_EXPORT_MAX_SESSIONS
    ids = list(qs.order_by("pk").values_list("pk", flat=True)[:limit + 1])
    if len(ids) > limit:
        raise ValidationError(f"Выбрано больше {limit} снимков. Сузьте фильтры перед экспортом.")
    return qs.filter(pk__in=ids), len(ids)


def export_bundle(qs, section, params):
    selection = None
    if section == "versions":
        selection = version_selection(qs, params)
        if not selection["form"].is_valid():
            raise ValidationError("Проверьте выбранные версии и базовую сборку.")
        qs = selected_scope(qs, selection["versions"]) if selection["versions"] else qs.none()
    qs, count = bounded_scope(qs)
    records = []
    registry = {}
    limitations = list(LIMITATIONS)
    if section in SECTIONS or section == "yolo":
        records = metric_rows(qs, section)
        registry = {r["key"]: METRICS[r["key"]].definition() for r in records}
        distributions = []
        if section in {"asr", "wake-word", "tts"}:
            distributions.extend({"key": section + "_error_types", "schema": r["schema"], "label": r["label"], "value": r["value"], "report_count": r["reports"]}
                                 for r in event_counts(qs, section, include_zero=True))
        if section == "asr":
            distributions.extend({"key": "asr_trial_commands", "schema": r["schema"], "label": r["label"], "value": r["value"]} for r in trial_commands(qs))
        if section == "safety":
            distributions.extend({"key": "safety_priorities", "schema": r["session__schema_version"], "label": r["name"], "value": r["count"]} for r in priority_counts(qs))
        if section == "yolo":
            classes = (ClassCount.objects.filter(session__in=qs).order_by("name").values("session__schema_version", "name").annotate(count=Sum("count"))[:settings.ANALYTICS_EXPORT_MAX_ROWS + 1])
            classes = list(classes)
            if len(classes) > settings.ANALYTICS_EXPORT_MAX_ROWS:
                raise ValidationError("Слишком много классов детекций. Сузьте фильтры.")
            distributions.extend({"key": "yolo_classes", "schema": r["session__schema_version"], "label": r["name"], "value": r["count"]} for r in classes)
        for row in distributions:
            row.update(unit="шт.", state="available")
            registry[row["key"]] = METRICS[row["key"]].definition()
        records.extend(distributions)
        # Percentiles are exported per session, never as a global percentile.
        for row in session_summaries(qs, section).iterator(chunk_size=200):
            records.append({"key": row["name"], "label": METRICS[row["name"]].label, "unit": METRICS[row["name"]].unit,
                            "schema": row["session__schema_version"], "session_id": str(row["session_id"]), "samples": row["n"],
                            "p50": row["p50"], "p95": row["p95"], "p99": row["p99"], "state": "session_percentiles"})
            if len(records) > settings.ANALYTICS_EXPORT_MAX_ROWS:
                raise ValidationError("Слишком много строк метрик. Сузьте фильтры.")
    elif section == "overview":
        keys = ["yolo_inference_ms", "vlm_response_ms", "confirmation_to_tts_ms", "yolo_to_confirmation_ms", "warnings",
                "critical_alerts", "stale_detections", "wake_activations", "commands_recognized", "voice_errors"]
        records = metric_rows(qs, "", keys=keys)
        registry = {key: METRICS[key].definition() for key in keys}
    elif section == "devices":
        fields = ("device_model", "android_version", "app_version", "model_version", "schema_version", "mode")
        if qs.exclude(device_model="").order_by().values(*fields).distinct().count() > 200:
            raise ValidationError("Выбрано больше 200 групп устройств. Сузьте фильтры.")
        for row in device_rows(qs):
            context = {key: row[key] for key in fields}
            for name, label, unit in [("fps", "Detection FPS", "кадр/с"), ("inference_ms", "YOLO inference", "мс"),
                                      ("ram_mb", "Память", "МБ"), ("yolo_to_confirmation_ms", "Подтверждение", "мс"),
                                      ("confirmation_to_tts_ms", "До речи", "мс"), ("errors", "Ошибки окна", "шт.")]:
                records.append({**context, "schema": row["schema_version"], "key": name, "label": label, "value": row.get(name), "unit": unit,
                                "samples": row.get("frames_total" if name == "fps" else "inference_count" if name == "inference_ms" else name + "_n"),
                                "report_count": row["sessions"], "state": value_state(row.get(name), row.get("inference_count" if name == "inference_ms" else name + "_n"))})
    elif section == "sessions":
        for row in qs.order_by("-imported_at", "pk").values("id", "schema_version", "tested_at", "device_model", "android_version",
                "app_version", "model_version", "mode", "test_type", "frames", "active_detection_ms", "duration_ms", "detections", "error_count"):
            row["session_id"] = str(row.pop("id"))
            row["schema"] = row.pop("schema_version")
            records.append(row)
    elif section == "versions":
        if len(selection["versions"]) >= 2:
            baseline = selection["form"].cleaned_data["baseline"] or selection["versions"][0]["key"]
            for row in compare(qs, selection["versions"], baseline):
                records.append({**row, "key": row["metric"], "schema": row["conditions"]["schema_version"]})
        limitations.append("Изменения не доказывают причинный эффект обновления приложения. Условия вне отчёта неизвестны.")
    if len(records) > settings.ANALYTICS_EXPORT_MAX_ROWS:
        raise ValidationError("Превышено ограничение строк. Сузьте фильтры.")
    # Totals remain separated by schema. No common cross-schema percentile/rate.
    summary = {str(row["schema_version"]): row for row in statistics(qs, by_schema=True)}
    if section == "overview":
        for schema, values in summary.items():
            for key, label, unit in [("sessions", "Тестовые снимки", "шт."), ("fps", "Detection FPS", "кадр/с"), ("frames", "Обработанные кадры", "шт."),
                                     ("detections", "Детекции", "шт."), ("errors", "Ошибки сохранённого окна", "шт.")]:
                records.append({"key": key, "label": label, "schema": int(schema), "value": values[key], "unit": unit,
                                "report_count": values["sessions"], "state": "missing" if values[key] is None else "available"})
    # Preserve definitions and comparison caveats in machine-readable outputs as well as HTML.
    for row in records:
        key = row.get("key")
        if key in METRICS:
            registry.setdefault(key, METRICS[key].definition())
        elif key == "inference_ms":
            registry.setdefault(key, METRICS["yolo_inference_ms"].definition())
        elif key == "fps":
            registry.setdefault(key, {"label": "Detection FPS", "unit": "кадр/с", "aggregation": "paired_frame_time_ratio",
                                      "required_source_fields": ["session.frames", "session.active_detection_ms"],
                                      "description": "1000 × SUM(frames) / SUM(active_detection_ms), только парные измерения с active_detection_ms>0.",
                                      "limitation": "Полная длительность сессии не используется. Это производительность, не качество детекции."})
        elif key:
            registry.setdefault(key, {"label": row.get("label", key), "unit": row.get("unit", "шт."), "aggregation": "normalized_count",
                                      "description": "Счётчик нормализованных снимков / доступных полей выбранной схемы; не rate и не accuracy."})
    return {"export_version": 1, "section": section, "generated_at": timezone.now().isoformat(),
            "source": "Authorized imported NaviSense technical snapshots / PostgreSQL", "selected_snapshots": count,
            "filters": {key: params.getlist(key) if key == "versions" else params[key] for key in params if key not in {"download", "format", "page"}},
            "metric_definitions": registry, "summary": summary, "rows": records, "limitations": limitations}


def serialize(bundle, output_format):
    limit = settings.ANALYTICS_EXPORT_MAX_BYTES
    if output_format == "json":
        content = json.dumps(bundle, cls=DjangoJSONEncoder, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    else:
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\r\n")
        writer.writeheader()
        rows = bundle["rows"] or [{"state": "missing", "label": "Нет данных"}]
        for row in rows:
            values = {"export_version": 1, "section": bundle["section"], "generated_at": bundle["generated_at"],
                      "source": bundle["source"], "filters": bundle["filters"], "limitations": bundle["limitations"],
                      "definition": bundle["metric_definitions"].get(row.get("key")), **row}
            writer.writerow({key: csv_cell(value) for key, value in values.items() if key in CSV_COLUMNS})
            if stream.tell() > limit:
                raise ValidationError("Экспорт превышает лимит размера. Сузьте фильтры.")
        content = stream.getvalue().encode("utf-8")
    if len(content) > limit:
        raise ValidationError("Экспорт превышает лимит размера. Сузьте фильтры.")
    return content


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def index(request):
    qs, filters = filtered(visible_sessions(request.user), request.GET)
    params = request.GET.copy()
    if not params.get("section"):
        params["section"] = "overview"
    if not params.get("format"):
        params["format"] = "json"
    form = ExportForm(params)
    if request.GET.get("download") == "1":
        known = set(SessionFilterForm.base_fields) | {"section", "format", "download", "versions", "baseline", "page"}
        if set(request.GET) - known or not form.is_valid() or not filters.is_valid():
            return JsonResponse({"error": "Проверьте параметры экспорта и фильтры."}, status=400)
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('statement_timeout', %s, true)", [str(settings.ANALYTICS_EXPORT_TIMEOUT_MS) + "ms"])
                bundle = export_bundle(qs, form.cleaned_data["section"], params)
            content = serialize(bundle, form.cleaned_data["format"])
        except ValidationError as error:
            return JsonResponse({"error": " ".join(error.messages)}, status=400)
        except DatabaseError:
            return JsonResponse({"error": "Не удалось подготовить экспорт за доступное время. Сузьте фильтры и повторите попытку."}, status=503)
        response = HttpResponse(content, content_type="application/json; charset=utf-8" if form.cleaned_data["format"] == "json" else "text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="navisense-{form.cleaned_data["section"]}.{form.cleaned_data["format"]}"'
        response["Cache-Control"] = "private, no-store"
        return response
    context = {"title": "Экспорт аналитики", "section": "export", "form": filters, "export_form": form,
               "filter_target": "#export-region", "analytics_links": section_links(request.GET), "max_sessions": settings.ANALYTICS_EXPORT_MAX_SESSIONS,
               "download_params": [(key, value) for key in params for value in params.getlist(key) if key not in {"download", "format", "section", "page"}]}
    context.update(filter_context(filters, request.GET))
    from core.http import partial_request
    return render(request, "analytics/extended/export_region.html" if partial_request(request) else "analytics/extended/export.html", context)
