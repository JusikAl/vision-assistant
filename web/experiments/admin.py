from django.contrib import admin
from core.admin import AuditedAdmin
from .models import Experiment


@admin.register(Experiment)
class ExperimentAdmin(AuditedAdmin):
    list_display = ["title", "owner", "model_type", "status", "updated_at"]
    list_filter = ["model_type", "status"]
    readonly_fields = ["owner", "model_type", "created_at", "updated_at"]
    # Creation and result membership use owner-checked platform forms.
    def has_add_permission(self, request):
        return False
