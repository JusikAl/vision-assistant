from django import forms
from django.conf import settings


class DonationForm(forms.Form):
    amount = forms.IntegerField(label="Сумма пожертвования, ₸")

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        low, high = settings.DONATION_MIN_KZT, settings.DONATION_MAX_KZT
        if not low <= amount <= high:
            raise forms.ValidationError(f"Укажите сумму от {low} до {high} ₸.")
        return amount
