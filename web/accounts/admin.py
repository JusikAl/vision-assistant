from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from core.admin import AuditedAdmin
from .models import User, UserProfile


@admin.register(User)
class PlatformUserAdmin(AuditedAdmin, UserAdmin):
    list_display = ["email", "username", "is_active", "is_staff"]
    ordering = ["email"]
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "username", "password1", "password2")}),)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset if request.user.is_superuser else queryset.filter(is_superuser=False)

    def get_fieldsets(self, request, obj=None):
        fields = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return fields
        return [(title, {**options, "fields": tuple(f for f in options["fields"] if f not in {"is_superuser", "user_permissions"})})
                for title, options in fields]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "groups" and not request.user.is_superuser:
            kwargs["queryset"] = Group.objects.filter(name__in=["User", "Tester", "Developer", "Admin"])
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and (obj is None or obj.pk != request.user.pk)


@admin.register(UserProfile)
class ProfileAdmin(AuditedAdmin):
    list_display = ["user", "display_name", "show_activity"]
    search_fields = ["user__username", "display_name"]
    list_select_related = ["user"]
