"""Selective SQL aggregation over authorized scope. No inference, no payload transfer."""
import math
from django.db.models import BigIntegerField, CharField, Count, F, FloatField, Func, Max, Min, Q, Sum, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, TruncDate
from reports.models import PriorityCount, SessionMetric, TestReport
from .registry import METRICS, definitions

STATE_LABELS = {"available": "Доступно", "missing": "Нет данных", "unsupported": "Источник не поддерживается", "insufficient": "Малая выборка", "invalid": "Некорректное значение"}


def finite(value):
    return value is not None and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0


def ratio(numerator, denominator):
    if not finite(numerator) or not finite(denominator) or denominator <= 0 or numerator > denominator:
        return None
    return 100 * numerator / denominator


def value_state(value, samples, *, supported=True):
    if not supported:
        return "unsupported"
    if value is None:
        return "missing"
    if not finite(value):
        return "invalid"
    return "insufficient" if samples is not None and samples < 5 else "available"


def metric_rows(qs, section, *, keys=None):
    specs = [METRICS[key] for key in keys] if keys is not None else [m for m in definitions(section) if m.aggregation != "distribution"]
    supported = [m for m in specs if m.schemas]
    means = [m for m in supported if m.aggregation == "weighted_mean"]
    counters = [m for m in supported if m.aggregation == "counter"]
    rows = []
    aggregates = {}
    if means:
        raw = (SessionMetric.objects.filter(session__in=qs, name__in=[m.source for m in means])
               .values("session__schema_version", "name").annotate(sessions=Count("id"), samples=Sum("n"),
                   measured_n=Sum("n", filter=Q(total__isnull=False, n__gt=0)), total_value=Sum("total", filter=Q(n__gt=0)),
                   minimum=Min(Cast(Func(F("session__metrics"), F("name"), Value("min"), function="jsonb_extract_path_text", output_field=CharField()), FloatField())),
                   maximum=Max(Cast(Func(F("session__metrics"), F("name"), Value("max"), function="jsonb_extract_path_text", output_field=CharField()), FloatField()))))
        for row in raw:
            aggregates[(row["name"], row["session__schema_version"])] = row
    counts = {}
    if counters:
        annotations = {}
        for index, spec in enumerate(counters):
            present = Q(counters__has_key=spec.source)
            annotations[f"value_{index}"] = Sum(Cast(KeyTextTransform(spec.source, "counters"), BigIntegerField()), filter=present)
            annotations[f"n_{index}"] = Count("pk", filter=present)
        counts = {row["schema_version"]: row for row in qs.order_by().values("schema_version").annotate(**annotations)}
    for spec in specs:
        schemas = spec.schemas or (None,)
        for schema in schemas:
            value, samples, observed, minimum, maximum, measured_n = None, 0, 0, None, None, None
            if spec.aggregation == "weighted_mean":
                row = aggregates.get((spec.source, schema))
                if row:
                    samples, observed, measured_n = row["samples"], row["sessions"], row["measured_n"]
                    if measured_n and finite(row["total_value"]):
                        value = row["total_value"] / measured_n
                    elif measured_n and row["total_value"] is not None:
                        value = float("nan")
                    minimum = row["minimum"] if finite(row["minimum"]) else None
                    maximum = row["maximum"] if finite(row["maximum"]) else None
            elif spec.aggregation == "counter":
                index = counters.index(spec)
                row = counts.get(schema, {})
                value, observed = row.get(f"value_{index}"), row.get(f"n_{index}", 0)
                samples = observed
            elif spec.aggregation == "paired_ratio":
                # Both results must be explicitly present in the SAME snapshot.
                scope = qs.filter(schema_version=schema, counters__has_keys=["commands_recognized", "commands_unknown"])
                positive = Cast(KeyTextTransform("commands_recognized", "counters"), BigIntegerField())
                negative = Cast(KeyTextTransform("commands_unknown", "counters"), BigIntegerField())
                paired = scope.aggregate(positive=Sum(positive), negative=Sum(negative), reports=Count("pk"))
                observed = paired["reports"]
                if paired["positive"] is not None and paired["negative"] is not None:
                    samples = paired["positive"] + paired["negative"]
                    value = ratio(paired["positive"], samples)
            state = value_state(value, measured_n if measured_n is not None else samples, supported=bool(spec.schemas))
            rows.append({"key": spec.key, "label": spec.label, "unit": spec.unit, "schema": schema,
                         "value": value if finite(value) else None, "state": state, "state_label": STATE_LABELS[state],
                         "samples": samples, "mean_samples": measured_n, "report_count": observed,
                         "minimum": minimum, "maximum": maximum, "description": spec.description, "limitation": spec.limitation,
                         "observed": observed > 0})
    return rows


def session_summaries(qs, section):
    names = [m.source for m in definitions(section) if m.schemas and m.aggregation == "weighted_mean"]
    # Projection avoids fetching TestSession.metrics/payload for each table row.
    rows = (SessionMetric.objects.filter(session__in=qs, name__in=names)
            .values("session_id", "name", "n", "total", "p50", "p95", "p99", "session__schema_version",
                    "session__device_model", "session__app_version", "session__tested_at")
            .order_by("-session__imported_at", "session_id", "name"))
    return rows


class JsonEventCount(Func):
    template = "jsonb_array_length(jsonb_path_query_array(%(expressions)s))"
    output_field = BigIntegerField()


ERROR_LABELS = {"init_failed": "Ошибка инициализации", "audio_failed": "Ошибка аудио", "recognition_failed": "Ошибка распознавания",
                "timeout": "Тайм-аут", "share_failed": "Ошибка экспорта на устройстве", "no_command": "Нет команды", "inference_failed": "Ошибка inference"}
COMMAND_LABELS = {"start": "Начать", "stop": "Остановить", "describe": "Описать", "describeEnvironment": "Описать окружение",
                  "repeat": "Повторить", "enableWarnings": "Включить предупреждения", "disableWarnings": "Выключить предупреждения", "help": "Помощь", "unknown": "Неизвестная команда"}


def event_counts(qs, section, include_zero=False):
    component = {"wake-word": "oww", "asr": "vosk", "tts": "tts"}.get(section)
    if component is None:
        return []
    from reports.importer import ERROR_CODES
    annotations = {code: Sum(JsonEventCount(F("payload"), Value(f'$.errors[*] ? (@.component == "{component}" && @.code == "{code}")')))
                   for code in sorted(ERROR_CODES)}
    values = (TestReport.objects.filter(session__in=qs, payload__has_key="errors").order_by()
              .values("session__schema_version").annotate(reports=Count("pk"), **annotations))
    return [{"schema": row["session__schema_version"], "label": ERROR_LABELS[code], "value": row[code], "reports": row["reports"]}
            for row in values for code in sorted(ERROR_CODES) if row[code] is not None and (include_zero or row[code] > 0)]


def trial_commands(qs):
    """Distribution of saved manual trials, never the distribution of all ASR commands."""
    from reports.importer import COMMANDS
    annotations = {command: Sum(JsonEventCount(F("payload"), Value(f'$.voice_trials[*] ? (@.recognized_command == "{command}")')))
                   for command in sorted(COMMANDS)}
    values = (TestReport.objects.filter(session__in=qs, payload__has_key="voice_trials").order_by()
              .values("session__schema_version").annotate(**annotations))
    return [{"schema": row["session__schema_version"], "label": COMMAND_LABELS[command], "value": row[command]}
            for row in values for command in sorted(COMMANDS) if row[command] is not None and row[command] > 0]


def priority_counts(qs):
    return list(PriorityCount.objects.filter(session__in=qs).order_by("session__schema_version", "name")
                .values("session__schema_version", "name").annotate(count=Sum("count")))


def component_charts(qs, section, rows=None):
    rows = metric_rows(qs, section) if rows is None else rows
    charts = []
    observed = [row for row in rows if row["value"] is not None]
    for unit in dict.fromkeys(row["unit"] for row in observed):
        values = [{"label": f'{row["label"]} · схема {row["schema"]} · n={row["samples"]}', "value": row["value"]} for row in observed if row["unit"] == unit]
        charts.append({"key": f"{section}-summary-{len(charts)}", "title": "Доступные показатели", "unit": unit, "kind": "bar", "rows": values})
    names = [m.source for m in definitions(section) if m.schemas and m.aggregation == "weighted_mean" and m.unit == "мс"]
    if names:
        daily = (SessionMetric.objects.filter(session__in=qs, name__in=names, total__isnull=False, n__gt=0, session__tested_at__isnull=False)
                 .annotate(day=TruncDate("session__tested_at")).values("day", "name", "session__schema_version", "session__app_version")
                 .annotate(total_value=Sum("total"), samples=Sum("n")).order_by("day", "name")[:366])
        values = [{"label": f'{r["day"]} · {METRICS[r["name"]].label} · s{r["session__schema_version"]} · {r["session__app_version"]} · n={r["samples"]}',
                   "value": r["total_value"] / r["samples"]} for r in daily if finite(r["total_value"]) and r["samples"]]
        if values:
            charts.append({"key": section+"-daily", "title": "Задержки по дате тестирования", "unit": "мс", "kind": "bar", "rows": values})
    if section in {"wake-word", "asr", "tts"}:
        values = event_counts(qs, section, include_zero=True)
        if values:
            charts.append({"key": section+"-errors", "title": "Типы ошибок в сохранённом окне", "unit": "шт.", "kind": "bar",
                           "rows": [{"label": f'{r["label"]} · s{r["schema"]}', "value": r["value"]} for r in values]})
    if section == "asr":
        values = trial_commands(qs)
        if values:
            charts.append({"key": "asr-trials", "title": "Команды в ручных попытках (не все команды ASR)", "unit": "шт.", "kind": "bar",
                           "rows": [{"label": f'{r["label"]} · s{r["schema"]}', "value": r["value"]} for r in values]})
    if section == "safety":
        values = priority_counts(qs)
        if values:
            charts.append({"key": "safety-priorities", "title": "Приоритеты предупреждений", "unit": "шт.", "kind": "bar",
                           "rows": [{"label": f'{r["name"]} · s{r["session__schema_version"]}', "value": r["count"]} for r in values]})
    return charts
