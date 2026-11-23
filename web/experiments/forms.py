from django import forms
from analyses.models import Analysis
from .models import Experiment


class ExperimentForm(forms.ModelForm):
    class Meta:
        model = Experiment
        fields = ["title", "description", "model_type", "question", "status", "analyses"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), "analyses": forms.CheckboxSelectMultiple}

    def __init__(self, *args, owner, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["analyses"].queryset = Analysis.objects.filter(user=owner).select_related("image")
        self.fields["analyses"].label = "Связанные результаты"

    def clean(self):
        data = super().clean()
        analyses = data.get("analyses")
        if analyses is not None and analyses.exclude(model_type=data.get("model_type")).exists():
            self.add_error("analyses", "Выберите результаты той же модели, что и эксперимент.")
        return data
