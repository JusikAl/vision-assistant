from django.contrib import admin
from core.admin import AuditedAdmin
from .models import TestReport, TestSession


class ReadOnlyReportAdmin(AuditedAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TestSession)
class SessionAdmin(ReadOnlyReportAdmin):
    list_display = ["id", "owner", "schema_version", "device_model", "app_version", "mode", "imported_at"]
    list_filter = ["schema_version", "mode", "test_type", "app_version"]
    search_fields = ["id", "source_id", "device_model", "owner__username"]
    list_select_related = ["owner"]
    ordering = ["-imported_at"]


@admin.register(TestReport)
class ReportAdmin(ReadOnlyReportAdmin):
    list_display = ["id", "session", "content_hash", "imported_at"]
    list_filter = ["session__schema_version", "imported_at"]
    search_fields = ["id", "content_hash", "session__owner__username"]
    list_select_related = ["session"]
