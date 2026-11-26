"""Compare explicit builds only inside matching reported cohorts, without causal claims."""
from django.db.models import Count, Max, Q, Sum
from django.db.models.fields.json import KeyTextTransform
from django.core.exceptions import ValidationError
from reports.models import SessionMetric
from .engine import finite
from .registry import METRICS

CONDITIONS = ["device_model", "android_version", "model_version", "mode", "test_type", "schema_version"]
COMPARISON_METRICS = ["yolo_inference_ms", "total_processing_ms", "ram_mb", "yolo_to_confirmation_ms",
                      "safety_confirmation_ms", "confirmation_to_tts_ms", "oww_inference_ms", "vosk_compute_ms", "vlm_response_ms"]


def with_build(qs):
    return qs.annotate(build=KeyTextTransform("version_code", "report__payload__app"))


def version_key(name, build):
    return name + ("#" + str(build) if build is not None else "")


def available_versions(qs):
    rows = (with_build(qs).exclude(app_version="").order_by().values("app_version", "build")
            .annotate(last=Max("imported_at")).order_by("-last", "app_version")[:200])
    return [{"key": version_key(row["app_version"], row["build"]), "name": row["app_version"], "build": row["build"],
             "label": row["app_version"] + (f' · сборка {row["build"]}' if row["build"] is not None else " · код сборки не указан")}
            for row in rows]


def selected_scope(qs, versions):
    condition = Q(pk__in=[])
    for version in versions:
        condition |= Q(app_version=version["name"], build=version["build"]) if version["build"] is not None else Q(app_version=version["name"], build__isnull=True)
    return with_build(qs).filter(condition)


def relative_change(base, candidate):
    if not finite(base) or not finite(candidate) or base == 0:
        return None
    return (candidate - base) / base * 100


def compare(qs, versions, baseline, max_groups=100):
    if len(versions) < 2:
        return []
    keys = {version["key"]: version for version in versions}
    base = keys[baseline]
    scope = selected_scope(qs, versions)
    valid_fps = Q(frames__isnull=False, active_detection_ms__gt=0)
    cohorts = list(scope.order_by().values("app_version", "build", *CONDITIONS).annotate(
        session_n=Count("pk"), frame_total=Sum("frames", filter=valid_fps), active_total=Sum("active_detection_ms", filter=valid_fps),
        error_total=Sum("error_count"), error_n=Count("pk", filter=Q(error_count__isnull=False)))
        .order_by(*CONDITIONS, "app_version", "build")[:max_groups * len(versions) + 1])
    if len(cohorts) > max_groups * len(versions):
        raise ValidationError("Слишком много групп условий. Сузьте период, устройство, модель или режим.")
    values = {}
    for cohort in cohorts:
        version = version_key(cohort["app_version"], cohort["build"])
        context = tuple(cohort[field] for field in CONDITIONS)
        values[(version, context, "fps")] = (cohort["frame_total"] * 1000 / cohort["active_total"] if cohort["active_total"] else None, cohort["frame_total"])
        values[(version, context, "sessions")] = (cohort["session_n"], cohort["session_n"])
        values[(version, context, "errors")] = (cohort["error_total"], cohort["error_n"])
    fields = ["session__" + field for field in CONDITIONS]
    metrics = (SessionMetric.objects.filter(session__in=scope, name__in=COMPARISON_METRICS)
               .annotate(build=KeyTextTransform("version_code", "session__report__payload__app"))
               .order_by().values("session__app_version", "build", "name", *fields)
               .annotate(total_value=Sum("total", filter=Q(n__gt=0)), measured_n=Sum("n", filter=Q(total__isnull=False, n__gt=0))))
    for metric in metrics:
        version = version_key(metric["session__app_version"], metric["build"])
        context = tuple(metric[field] for field in fields)
        value = metric["total_value"] / metric["measured_n"] if metric["measured_n"] and finite(metric["total_value"]) else None
        values[(version, context, metric["name"])] = (value, metric["measured_n"])
    contexts = sorted({context for _, context, _ in values}, key=lambda item: tuple(str(value) for value in item))
    result = []
    for candidate in versions:
        if candidate["key"] == baseline:
            continue
        for context in contexts:
            condition = dict(zip(CONDITIONS, context))
            for key in ["fps", *COMPARISON_METRICS, "sessions", "errors"]:
                left, left_n = values.get((baseline, context, key), (None, None))
                right, right_n = values.get((candidate["key"], context, key), (None, None))
                if left is None and right is None:
                    continue
                warnings = []
                if not all(context[:4]):
                    warnings.append("Не указаны устройство, Android, модель или режим.")
                if condition["schema_version"] == 1:
                    warnings.append("Schema 1 не позволяет подтвердить независимость сессий и условия теста.")
                if not finite(left) or not finite(right):
                    warnings.append("Нет пары доступных значений в этой группе условий.")
                if not left_n or not right_n or min(left_n or 0, right_n or 0) < 5:
                    warnings.append("Недостаточная выборка: менее 5 соответствующих измерений.")
                if left_n != right_n:
                    warnings.append("Размеры выборок различаются; сравниваются взвешенные средние, а не суммы.")
                comparable = finite(left) and finite(right) and all(context[:4]) and condition["schema_version"] != 1 and min(left_n or 0, right_n or 0) >= 5
                if key in {"sessions", "errors"}:
                    comparable = False
                    warnings.append("Объёмы снимков и ошибки ограниченного окна не являются сопоставимыми rates; подходящего знаменателя нет.")
                difference = right - left if comparable else None
                relative = relative_change(left, right) if comparable else None
                direction = "higher" if key == "fps" else METRICS[key].direction if key in METRICS else "neutral"
                change = "Нет сопоставимого изменения"
                if comparable:
                    if difference == 0:
                        change = "Без изменения"
                    elif direction == "neutral":
                        change = "Значение выше" if difference > 0 else "Значение ниже"
                    elif (difference > 0) == (direction == "higher"):
                        change = "Производительность выше по этому показателю"
                    else:
                        change = "Производительность ниже по этому показателю"
                result.append({"metric": key, "label": METRICS[key].label if key in METRICS else {"fps": "Detection FPS", "sessions": "Тестовые снимки", "errors": "Ошибки в сохранённых окнах"}[key],
                    "unit": METRICS[key].unit if key in METRICS else "кадр/с" if key == "fps" else "шт.",
                    "baseline": base["label"], "candidate": candidate["label"], "conditions": condition,
                    "base_value": left if finite(left) else None, "candidate_value": right if finite(right) else None,
                    "base_n": left_n, "candidate_n": right_n, "absolute_change": difference, "relative_change": relative,
                    "comparable": comparable, "change": change, "warnings": warnings})
    return result
