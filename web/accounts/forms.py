from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from .models import User, UserProfile


class RegistrationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Пользователь с таким email уже существует.")
        return email


class EmailAuthenticationForm(AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autocomplete": "username"}))

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()


class ProfileForm(forms.ModelForm):
    display_name = forms.CharField(label="Отображаемое имя", max_length=80, required=False)
    biography = forms.CharField(label="О себе", max_length=2000, required=False, widget=forms.Textarea)
    show_activity = forms.BooleanField(label="Показывать публикации в публичном профиле", required=False)

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        profile = UserProfile.objects.filter(user=self.instance).first() if self.instance.pk else None
        if profile:
            for key in ("display_name", "biography", "show_activity"):
                self.fields[key].initial = getattr(profile, key)

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            UserProfile.objects.update_or_create(user=user, defaults={key: self.cleaned_data[key] for key in ("display_name", "biography", "show_activity")})
        return user
