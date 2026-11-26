from django import forms
from .models import BetaApplication


class BetaApplicationForm(forms.ModelForm):
    consent = forms.BooleanField(label="Согласен на обработку данных заявки для участия в тестировании")

    class Meta:
        model = BetaApplication
        fields = ["device_model", "motivation", "consent"]
