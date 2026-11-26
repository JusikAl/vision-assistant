import uuid
from django.db.models import F, Q
from .forms import SessionFilterForm


def filtered(qs, params):
    form = SessionFilterForm(params)
    if not form.is_valid():
        return qs.none(), form
    data = form.cleaned_data
    qs = qs.filter(test_type=data.get("test_type") or "telemetry")
    if data.get("compare_devices"):
        qs = qs.filter(device_model__in=data["compare_devices"])
    for field, key in [("device_model", "device"), ("android_version", "android"), ("app_version", "app"), ("model_version", "model"), ("mode", "mode"), ("schema_version", "schema")]:
        if data.get(key):
            qs = qs.filter(**{field: data[key]})
    # Never pretend the import date is the date of the test.
    if data.get("start"):
        qs = qs.filter(tested_at__date__gte=data["start"])
    if data.get("end"):
        qs = qs.filter(tested_at__date__lte=data["end"])
    if data.get("q"):
        condition = Q(device_model__icontains=data["q"]) | Q(source_id__icontains=data["q"])
        try:
            condition |= Q(pk=uuid.UUID(data["q"]))
        except ValueError:
            pass
        qs = qs.filter(condition)
    sort = data.get("sort") or "-imported_at"
    ordering = F(sort[1:]).desc(nulls_last=True) if sort.startswith("-") else F(sort).asc(nulls_last=True)
    return qs.order_by(ordering, "pk"), form


def filter_context(form, params, *, sessions=False, devices=None):
    """Presentation only: keep the validated selection and existing filter semantics."""
    active = []
    for name in ("q", "start", "end", "device", "compare_devices", "android", "app", "model", "mode", "schema", "test_type", "device_sort", "sort"):
        if params.get(name):
            active.append({"label": form.fields[name].label, "value": params.get(name)})
    selected = {value.strip() for value in params.get("compare_devices", "").split(",") if value.strip()}
    choices = [{"value": name, "selected": name in selected} for name in (devices or [])]
    return {"active_filters": active, "device_choices": choices, "is_sessions": sessions}
