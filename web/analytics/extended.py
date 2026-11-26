from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.vary import vary_on_headers
from core.http import partial_request
from reports.access import visible_sessions
from reports.queries import filter_context, filtered
from .engine import component_charts, metric_rows, session_summaries
from .forms import VersionSelectionForm, compatible_query
from .registry import LIMITATIONS, METRICS, SECTIONS, definitions
from .versions import available_versions, compare


def section_links(params):
    items = [("overview", "Обзор", "analytics"), ("yolo", "YOLO", "yolo_analytics"),
             *[(key, values[0], key.replace("-", "_")+"_analytics") for key, values in SECTIONS.items()],
             ("devices", "Устройства", "device_analytics"), ("versions", "Сравнение версий", "version_comparison"),
             ("sessions", "Тестовые сессии", "test_sessions"), ("export", "Экспорт", "analytics_export")]
    result = []
    groups = {"overview": "Обзор", "yolo": "Компьютерное зрение", "depth": "Компьютерное зрение",
              "safety": "Предупреждения и речь", "scene": "Предупреждения и речь", "tts": "Предупреждения и речь",
              "wake-word": "Голосовой помощник", "asr": "Голосовой помощник", "vlm": "Визуальные языковые модели",
              "devices": "Производительность", "versions": "Производительность", "sessions": "Производительность", "export": "Отчёты"}
    for key, label, url_name in items:
        query = compatible_query(params, section=key)
        result.append({"key": key, "label": label, "url_name": url_name, "group": groups[key], "url": reverse(url_name) + ("?" + query if query else "")})
    return result


def component_data(qs, section):
    rows = metric_rows(qs, section)
    return {"rows": rows, "charts": component_charts(qs, section, rows=rows)}


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def component(request, section):
    if section not in SECTIONS:
        return JsonResponse({"error": "Неизвестный раздел."}, status=404)
    qs, form = filtered(visible_sessions(request.user), request.GET)
    data = component_data(qs, section)
    params = request.GET.copy()
    params.pop("page", None)
    summaries = Paginator(session_summaries(qs, section), 20).get_page(request.GET.get("page"))
    for row in summaries:
        row.update(label=METRICS[row["name"]].label, unit=METRICS[row["name"]].unit)
    query = compatible_query(request.GET)
    context = {"title": SECTIONS[section][0], "description": SECTIONS[section][1], "section": section, "form": form,
               "metric_rows": data["rows"], "observed_metrics": [r for r in data["rows"] if r["observed"]],
               "charts": data["charts"], "limitations": LIMITATIONS, "metric_definitions": definitions(section),
               "page_obj": summaries, "query_string": params.urlencode(),
               "session_count": qs.count(), "filter_target": "#extended-region", "analytics_links": section_links(request.GET),
               "chart_url": reverse("telemetry_data") + "?section=" + section + ("&" + query if query else ""),
               "export_query": query + ("&" if query else "") + "section=" + section,
               "related_sessions_url": reverse("test_sessions") + ("?" + query if query else "")}
    context.update(filter_context(form, request.GET))
    return render(request, "analytics/extended/region.html" if partial_request(request) else "analytics/extended/page.html", context)


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
def data(request, section):
    qs, form = filtered(visible_sessions(request.user), request.GET)
    if section == "versions" and form.is_valid():
        result = comparison_data(qs, request.GET)
        if result["form"].is_valid():
            return JsonResponse({"charts": version_charts(result["rows"])}, json_dumps_params={"allow_nan": False})
    if section not in SECTIONS or not form.is_valid():
        return JsonResponse({"error": "Проверьте раздел и фильтры.", "charts": []}, status=400)
    return JsonResponse(component_data(qs, section), json_dumps_params={"allow_nan": False})


def version_selection(qs, params):
    choices = available_versions(qs)
    bound = params.copy()
    if not bound.getlist("versions") and len(choices) >= 2:
        bound.setlist("versions", [choices[1]["key"], choices[0]["key"]])
    if bound.getlist("versions") and not bound.get("baseline"):
        # Keep the baseline explicit: native multiselect submits DOM order, which
        # can differ from the initial chronological selection order.
        bound["baseline"] = bound.getlist("versions")[0]
    form = VersionSelectionForm(bound, choices=choices)
    selected = []
    if form.is_valid():
        keys = form.cleaned_data["versions"]
        selected = [next(choice for choice in choices if choice["key"] == key) for key in keys]
    return {"form": form, "versions": selected, "choices": choices}


def comparison_data(qs, params):
    data = version_selection(qs, params)
    data["rows"] = []
    if data["form"].is_valid() and len(data["versions"]) >= 2:
        try:
            baseline = data["form"].cleaned_data["baseline"] or data["versions"][0]["key"]
            data["rows"] = compare(qs, data["versions"], baseline)
        except ValidationError as error:
            data["form"].add_error(None, error)
    return data


@login_required
@permission_required("reports.view_analytics", raise_exception=True)
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def version_comparison(request):
    qs, form = filtered(visible_sessions(request.user), request.GET)
    data = comparison_data(qs, request.GET)
    params = request.GET.copy()
    params.pop("page", None)
    context = {"title": "Сравнение версий приложения", "section": "versions", "form": form, "version_form": data["form"],
               "page_obj": Paginator(data["rows"], 30).get_page(request.GET.get("page")), "versions": data["versions"],
               "query_string": params.urlencode(), "filter_target": "#versions-region", "analytics_links": section_links(request.GET),
               "limitations": LIMITATIONS, "export_query": params.urlencode() + ("&" if params else "") + "section=versions"}
    context["charts"] = version_charts(data["rows"])
    context["chart_url"] = reverse("telemetry_data") + "?section=versions&" + params.urlencode()
    context.update(filter_context(form, request.GET))
    return render(request, "analytics/extended/versions_region.html" if partial_request(request) else "analytics/extended/versions.html", context)


def version_charts(rows):
    charts = []
    for key in dict.fromkeys(row["metric"] for row in rows if row["comparable"]):
        selected = [row for row in rows if row["metric"] == key and row["comparable"]][:10]
        values = []
        for row in selected:
            context = row["conditions"]
            label = f'{context["device_model"]} · Android {context["android_version"]} · {context["model_version"]} · {context["mode"]} · s{context["schema_version"]}'
            values.extend([{"label": f'{row["baseline"]} · {label} · n={row["base_n"]}', "value": row["base_value"]},
                           {"label": f'{row["candidate"]} · {label} · n={row["candidate_n"]}', "value": row["candidate_value"]}])
        charts.append({"key": "versions-"+key, "title": selected[0]["label"], "unit": selected[0]["unit"], "kind": "bar", "rows": values})
    return charts[:6]
