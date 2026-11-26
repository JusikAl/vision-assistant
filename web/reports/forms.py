from django import forms


class ReportImportForm(forms.Form):
    report = forms.FileField(label="JSON-отчёт", widget=forms.ClearableFileInput(attrs={"accept": ".json,application/json"}))
    consent = forms.BooleanField(label="Согласен передать технический отчёт уполномоченным разработчикам", help_text="Кадры, звук, геолокация и идентификаторы устройства не сохраняются. Свой отчёт можно удалить.")


class SessionFilterForm(forms.Form):
    q = forms.CharField(label="Поиск по ID или модели", required=False, max_length=120)
    start = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    device = forms.CharField(label="Модель устройства", required=False, max_length=120)
    compare_devices = forms.CharField(label="Сравнить модели через запятую", required=False, max_length=1200, help_text="Не более 10 моделей. Пустое поле — все модели.")
    device_sort = forms.ChoiceField(label="Порядок устройств", required=False, choices=[("model", "По модели"), ("fps", "По FPS (убывание)"), ("inference", "По inference (возрастание)"), ("errors", "По ошибкам (убывание)")])
    android = forms.CharField(label="Android SDK", required=False, max_length=32)
    app = forms.CharField(label="Версия приложения", required=False, max_length=64)
    model = forms.CharField(label="Версия AI-модели", required=False, max_length=120)
    mode = forms.ChoiceField(label="Режим", required=False, choices=[("", "Все режимы"), ("offline", "Offline"), ("connected", "Connected")])
    test_type = forms.ChoiceField(label="Тип теста", required=False, initial="telemetry", choices=[("telemetry", "Телеметрия"), ("controlled", "Контролируемый тест")])
    schema = forms.ChoiceField(label="Формат метрик", required=False, choices=[("", "Все (раздельные метрики)"), ("1", "Schema 1"), ("2", "Schema 2")])
    sort = forms.ChoiceField(label="Сортировка", required=False, choices=[("-imported_at", "Сначала новые"), ("imported_at", "Сначала старые"), ("device_model", "Устройство"), ("-frames", "Число кадров"), ("-error_count", "Ошибки")])

    def clean_compare_devices(self):
        models = [value.strip() for value in self.cleaned_data["compare_devices"].split(",") if value.strip()]
        if len(models) > 10 or any(len(value) > 120 for value in models):
            raise forms.ValidationError("Укажите не более 10 моделей длиной до 120 символов.")
        return models

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            raise forms.ValidationError("Дата начала не может быть позже даты окончания.")
        return data
