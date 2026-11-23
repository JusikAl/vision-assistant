from django.contrib import admin
from core.permissions import is_admin
from .models import AuditLog, audit

admin.site.has_permission = lambda request: is_admin(request.user)


class AuditedAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        audit(request.user, "admin.update" if change else "admin.create", obj)

    def delete_model(self, request, obj):
        audit(request.user, "admin.delete", obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            audit(request.user, "admin.delete", obj)
        super().delete_queryset(request, queryset)


@admin.register(AuditLog)
class AuditAdmin(admin.ModelAdmin):
    list_display = ["created_at", "actor", "action", "object_type", "object_id"]
    list_filter = ["action", "object_type"]
    search_fields = ["actor__email", "object_id"]
    readonly_fields = ["id", "actor", "action", "object_type", "object_id", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
