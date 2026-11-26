from django import forms
from reports.forms import SessionFilterForm


class VersionSelectionForm(forms.Form):
    versions = forms.MultipleChoiceField(label="Версии и сборки для сравнения", required=False, widget=forms.SelectMultiple(attrs={"size": 5}), help_text="От 2 до 5 версий. На компьютере используйте Ctrl/Command для нескольких вариантов.")
    baseline = forms.ChoiceField(label="Базовая версия", required=False)

    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, **kwargs)
        values = [(row["key"], row["label"]) for row in choices]
        self.fields["versions"].choices = values
        self.fields["baseline"].choices = [("", "Первая из выбранных")] + values

    def clean(self):
        data = super().clean()
        chosen = data.get("versions", [])
        if chosen and not 2 <= len(chosen) <= 5:
            raise forms.ValidationError("Выберите от 2 до 5 версий.")
        if data.get("baseline") and data["baseline"] not in chosen:
            raise forms.ValidationError("Базовая версия должна входить в выбранные.")
        return data


EXPORT_SECTIONS = [(value, label) for value, label in [
    ("overview", "Overview"), ("yolo", "YOLO"), ("depth", "Depth"), ("safety", "Safety"), ("scene", "Smart Scene Analyzer"),
    ("tts", "TTS"), ("wake-word", "Wake Word"), ("asr", "ASR"), ("vlm", "VLM"), ("devices", "Устройства"), ("versions", "Сравнение версий"), ("sessions", "Тестовые сессии")]]


class ExportForm(forms.Form):
    section = forms.ChoiceField(label="Раздел", choices=EXPORT_SECTIONS, initial="overview")
    format = forms.ChoiceField(label="Формат", choices=[("json", "JSON"), ("csv", "CSV")], initial="json")


COMMON_FILTERS = {"q", "start", "end", "device", "compare_devices", "android", "app", "model", "mode", "schema", "test_type"}


def compatible_query(params, *, section=None):
    clean = params.copy()
    for key in list(clean):
        if key not in COMMON_FILTERS or (section == "versions" and key == "app"):
            clean.pop(key, None)
    return clean.urlencode()
