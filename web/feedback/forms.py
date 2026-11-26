from django import forms
from django.db.models import Q
from accounts.models import User
from reports.models import TestSession
from .models import BugComment, BugReport, FeatureComment, FeatureRequest


class BugForm(forms.ModelForm):
    class Meta:
        model = BugReport
        fields = ["title", "description", "category", "steps", "expected", "actual", "app_version", "android_version", "device_model", "priority", "is_private", "session"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["title"].label = "Коротко о проблеме"
        self.fields["description"].help_text = "Что произошло и как это повлияло на использование приложения?"
        self.fields["steps"].help_text = "Если можете, перечислите действия перед появлением проблемы."
        self.fields["category"].required = False
        self.fields["priority"].required = False
        self.fields["session"].queryset = TestSession.objects.filter(owner=user)
        self.fields["session"].help_text = "Можно прикрепить только свою сессию. Сначала импортируйте JSON в разделе отчётов."

    def clean_category(self):
        return self.cleaned_data["category"] or "other"

    def clean_priority(self):
        return self.cleaned_data["priority"] or "medium"


class BugManagementForm(forms.ModelForm):
    class Meta:
        model = BugReport
        fields = ["status", "priority", "assigned_to"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = User.objects.filter(is_active=True).filter(Q(groups__name__in=["Developer", "Admin"]) | Q(is_superuser=True)).distinct()
        self.fields["assigned_to"].label_from_instance = lambda u: u.username


class BugCommentForm(forms.ModelForm):
    class Meta:
        model = BugComment
        fields = ["body"]


class FeatureForm(forms.ModelForm):
    class Meta:
        model = FeatureRequest
        fields = ["title", "description"]


class FeatureManagementForm(forms.ModelForm):
    class Meta:
        model = FeatureRequest
        fields = ["status", "official_response"]


class FeatureCommentForm(forms.ModelForm):
    class Meta:
        model = FeatureComment
        fields = ["body"]
