"""SQL aggregates over authorized, filtered reports. No model inference or payload scans."""
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.db.models import Count, Min, Q, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.vary import vary_on_headers
from reports.access import visible_sessions
from reports.models import ClassCount, PriorityCount, SessionMetric
from reports.queries import filter_context, filtered
from core.http import partial_request


def selection(request):
    return filtered(visible_sessions(request.user), request.GET)


def statistics(qs, *, by_schema=False):
    valid_fps = Q(frames__isnull=False, active_detection_ms__gt=0)
    annotations = dict(sessions=Count("id"), reports=Count("report"), devices=Count("device_model", distinct=True, filter=~Q(device_model="")),
                          frame_total=Sum("frames"), detection_total=Sum("detections"), errors=Sum("error_count"),
                          command_total=Sum("commands"), critical=Sum("critical_alerts"),
                          fps_frames=Sum("frames", filter=valid_fps), fps_ms=Sum("active_detection_ms", filter=valid_fps),
                          fps_sessions=Count("id", filter=valid_fps), schema_count=Count("schema_version", distinct=True), schema_min=Min("schema_version"))
    rows = list(qs.order_by().values("schema_version").annotate(**annotations).order_by("schema_version")) if by_schema else [qs.aggregate(**annotations)]
    for values in rows:
        values["fps"] = values["fps_frames"] * 1000 / values["fps_ms"] if values["fps_ms"] else None
        values.update(frames=values.pop("frame_total"), detections=values.pop("detection_total"), commands=values.pop("command_total"))
    return rows if by_schema else rows[0]


def metric_aggregates(qs):
    rows = list(SessionMetric.objects.filter(session__in=qs).values("session__schema_version", "name")
                .annotate(sessions=Count("id"), samples=Sum("n"),
                          measured_n=Sum("n", filter=Q(total__isnull=False)), total=Sum("total"))
                .order_by("session__schema_version", "name"))
    for row in rows:
        row["mean"] = row["total"] / row["measured_n"] if row["measured_n"] else None
        row["unit"] = "confidence" if row["name"] in {"confidence", "oww_score_peak"} else "МБ" if row["name"] == "ram_mb" else "RMS" if row["name"] == "microphone_rms" else "мс"
    return rows


def device_rows(qs, sort="model", include_metrics=True):
    valid_fps = Q(frames__isnull=False, active_detection_ms__gt=0)
    rows = qs.exclude(device_model="").values("device_model", "android_version", "app_version", "model_version", "schema_version", "mode")
    rows = list(rows.annotate(sessions=Count("id"), frames_total=Sum("frames", filter=valid_fps),
                             active_ms=Sum("active_detection_ms", filter=valid_fps), errors=Sum("error_count"),
                             inference_sum=Sum("inference_sum_ms"), inference_count=Sum("inference_n"),
                             duration_total_ms=Sum("duration_ms"))
                .order_by("device_model", "app_version", "model_version", "schema_version", "mode")[:200])
    for row in rows:
        row["fps"] = row["frames_total"] * 1000 / row["active_ms"] if row["active_ms"] else None
        row["inference_ms"] = row["inference_sum"] / row["inference_count"] if row["inference_count"] else None
        row["duration_ms"] = row["duration_total_ms"]
    group_fields = ["device_model", "android_version", "app_version", "model_version", "schema_version", "mode"]
    by_group = {tuple(row[key] for key in group_fields): row for row in rows}
    metric_fields = ["session__" + key for key in group_fields]
    aggregates = (SessionMetric.objects.filter(session__in=qs, name__in=["ram_mb", "yolo_to_confirmation_ms", "confirmation_to_tts_ms"])
                  .values(*metric_fields, "name")
                  .annotate(total_value=Sum("total"), measured_n=Sum("n", filter=Q(total__isnull=False)))) if include_metrics else []
    for value in aggregates:
        row = by_group.get(tuple(value[key] for key in metric_fields))
        if row is not None:
            row[value["name"]] = value["total_value"] / value["measured_n"] if value["measured_n"] else None
            row[value["name"] + "_n"] = value["measured_n"]
    if sort in {"fps", "inference", "errors"}:
        field = "inference_ms" if sort == "inference" else sort
        direction = 1 if sort == "inference" else -1
        rows.sort(key=lambda row: (row[field] is None, direction * row[field] if row[field] is not None else 0, row["device_model"]))
    return rows


def charts(qs, devices=None):
    result = []

    def chart(key, title, rows, label, value, unit="шт.", kind="bar"):
        values = [{"label": str(label(r)), "value": value(r)} for r in rows]
        result.append({"key": key, "title": title, "unit": unit, "kind": kind, "rows": values})

    daily = list(qs.filter(tested_at__isnull=False).annotate(day=TruncDate("tested_at")).values("day").annotate(n=Count("id"), errors=Sum("error_count")).order_by("day")[:366])
    chart("sessions", "Сессии по дате тестирования", daily, lambda r: r["day"], lambda r: r["n"], kind="line")
    valid = Q(frames__isnull=False, active_detection_ms__gt=0)
    fps = list(qs.filter(valid).values("schema_version", "app_version", "model_version").annotate(frames_total=Sum("frames"), ms=Sum("active_detection_ms")).order_by("schema_version", "app_version", "model_version")[:50])
    chart("fps", "Производительность детекции", fps, lambda r: f's{r["schema_version"]} / {r["app_version"]} / {r["model_version"] or "модель не указана"}', lambda r: round(r["frames_total"] * 1000 / r["ms"], 2), "кадр/с")
    classes = ClassCount.objects.filter(session__in=qs).values("name", "session__schema_version").annotate(n=Sum("count")).order_by("-n", "name")[:30]
    chart("classes", "Детекции по классам", classes, lambda r: f'{r["name"]} (s{r["session__schema_version"]})', lambda r: r["n"])
    alerts = PriorityCount.objects.filter(session__in=qs).values("name", "session__schema_version").annotate(n=Sum("count")).order_by("session__schema_version", "name")
    chart("priorities", "Предупреждения по приоритетам", alerts, lambda r: f'{r["name"]} (s{r["session__schema_version"]})', lambda r: r["n"])
    devices = device_rows(qs, include_metrics=False) if devices is None else devices
    chart("devices", "Сравнение моделей устройств", devices, lambda r: f'{r["device_model"]} / s{r["schema_version"]} / {r["app_version"]} / {r["model_version"]} / {r["mode"]}', lambda r: round(r["fps"], 2) if r["fps"] is not None else None, "кадр/с")
    modes = qs.exclude(mode="").values("mode").annotate(n=Count("id")).order_by("mode")
    chart("modes", "Режимы работы", modes, lambda r: r["mode"], lambda r: r["n"])
    chart("errors", "Ошибки в сохранённом окне отчёта", daily, lambda r: r["day"], lambda r: r["errors"], kind="line")
    versions = qs.exclude(app_version="").values("app_version").annotate(n=Count("id")).order_by("app_version")[:50]
    chart("versions", "Версии приложения", versions, lambda r: r["app_version"], lambda r: r["n"])
    return result


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def overview(request, section="overview"):
    qs, form = selection(request)
    params = request.GET.copy()
    params.pop("page", None)
    metrics = metric_aggregates(qs)
    devices = device_rows(qs, form.cleaned_data.get("device_sort", "model"))
    # Choices are drawn from the user's authorized scope, never from all devices.
    available_devices = sorted({row["device_model"] for row in devices})
    selected_names = [value.strip() for value in request.GET.get("compare_devices", "").split(",") if value.strip()]
    if selected_names:
        available_devices = list(visible_sessions(request.user).exclude(device_model="").order_by("device_model").values_list("device_model", flat=True).distinct()[:200])
    summaries = SessionMetric.objects.filter(session__in=qs, name="yolo_inference_ms").select_related("session").order_by("-session__imported_at", "pk")
    context = {"title": {"overview": "AI Analytics", "yolo": "YOLO Analytics", "devices": "Device Analytics"}[section],
               "section": section, "form": form, "stats": statistics(qs), "metric_aggregates": metrics,
               "device_rows": devices, "charts": charts(qs, devices=devices),
               "page_obj": Paginator(summaries, 20).get_page(request.GET.get("page")),
               "query_string": params.urlencode(), "chart_url": reverse("telemetry_data") + "?" + request.GET.urlencode()}
    context.update(filter_context(form, request.GET, devices=available_devices))
    context["schema_stats"] = statistics(qs, by_schema=True) if context["stats"]["schema_count"] > 1 else []
    context["filter_target"] = "#analytics-region"
    groups = [("Производительность", "Частота тестирования и скорость обработки кадров", {"sessions", "fps"}),
              ("Результаты распознавания", "Число детекций и предупреждений, сохранённых в отчётах", {"classes", "priorities"}),
              ("Устройства", "Сопоставляйте результаты с учётом условий теста", {"devices"}),
              ("Режимы, ошибки и версии", "Дополнительные распределения для выбранного периода", {"modes", "errors", "versions"})]
    context["chart_groups"] = [{"title": title, "description": description, "charts": [chart for chart in context["charts"] if chart["key"] in keys], "collapsed": index == 3}
                               for index, (title, description, keys) in enumerate(groups)]
    context["headline_metrics"] = [row for row in metrics if row["name"] in {"yolo_inference_ms", "confirmation_to_tts_ms", "vlm_response_ms"}]
    from .extended import section_links
    from .forms import compatible_query
    context["export_query"] = compatible_query(request.GET) + "&section=" + section
    if section == "overview":
        from .engine import metric_rows
        from .registry import METRICS
        # Reuse the existing metric aggregate; one additional SQL query for counters.
        counters = metric_rows(qs, "", keys=["warnings", "critical_alerts", "stale_detections", "wake_activations", "commands_recognized", "voice_errors"])
        summary_rows = [{"key": row["name"], "label": METRICS[row["name"]].label, "schema": row["session__schema_version"],
                         "value": row["mean"], "samples": row["measured_n"], "unit": METRICS[row["name"]].unit}
                        for row in metrics if row["name"] in {"yolo_inference_ms", "safety_confirmation_ms", "yolo_to_confirmation_ms", "confirmation_to_tts_ms", "oww_inference_ms", "vosk_compute_ms", "vlm_response_ms"}]
        summary_rows.extend(row for row in counters if row["observed"])
        links = {item["key"]: item["url"] for item in section_links(request.GET)}
        context["component_overview"] = [{"label": label, "url": links[key], "rows": [row for row in summary_rows if METRICS[row["key"]].section in sections], "missing": missing}
             for key, label, sections, missing in [("yolo", "Компьютерное зрение", {"yolo"}, "Depth inference: источник не поддерживается."),
                 ("safety", "Safety", {"safety"}, "Отсутствующие этапы подтверждения не восстанавливаются."),
                 ("tts", "Речь", {"tts"}, "Очередь и число озвученных сообщений не экспортируются."),
                 ("asr", "Голосовой помощник", {"wake-word", "asr"}, "Точность ASR и wake word без эталона недоступна."),
                 ("vlm", "VLM", {"vlm"}, "Cold/warm и исходы запросов не экспортируются.")]]
    template = "analytics/partials/page.html" if partial_request(request) else "analytics/telemetry.html"
    return render(request, template, context)


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
def data(request):
    if request.GET.get("section"):
        from .extended import data as extended_data
        return extended_data(request, request.GET["section"])
    qs, form = selection(request)
    return JsonResponse({"charts": charts(qs)}, status=200 if form.is_valid() else 400)
