from django.contrib import admin

from core.admin import AuditedAdmin
from .models import ApiCall, DeviceToken


@admin.register(DeviceToken)
class DeviceTokenAdmin(AuditedAdmin):
    list_display = ["name", "user", "prefix", "created_at", "last_used_at", "revoked_at"]
    list_filter = ["revoked_at"]
    search_fields = ["name", "user__email", "prefix"]
    readonly_fields = ["user", "prefix", "created_at", "last_used_at"]
    fields = ["user", "name", "prefix", "created_at", "last_used_at", "revoked_at"]

    def has_add_permission(self, request):
        return False  # Keys are issued in the profile, where the key is shown once.


@admin.register(ApiCall)
class ApiCallAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "status", "token"]
    list_filter = ["kind", "status"]
    readonly_fields = ["token", "kind", "status", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
