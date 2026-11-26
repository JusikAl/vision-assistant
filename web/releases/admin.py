from django.contrib import admin, messages
from django.contrib.auth.models import Group
from django.db import transaction
from core.admin import AuditedAdmin
from core.models import audit
from .models import AppRelease, BetaApplication


@admin.register(AppRelease)
class ReleaseAdmin(AuditedAdmin):
    list_display = ["version_name", "version_code", "release_date", "channel", "is_published", "is_active"]
    list_filter = ["channel", "is_published", "is_active"]
    search_fields = ["version_name", "description"]
    ordering = ["-release_date", "-version_code"]
    actions = ["activate", "withdraw"]

    @admin.action(description="Опубликовать и сделать текущей одну версию", permissions=["change"])
    def activate(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Выберите ровно один релиз.", messages.ERROR)
            return
        with transaction.atomic():
            release = queryset.select_for_update().get()
            AppRelease.objects.filter(is_active=True).update(is_active=False)
            release.is_published, release.is_active = True, True
            release.full_clean()
            release.save()
            audit(request.user, "release.activate", release)

    @admin.action(description="Снять версии с публикации", permissions=["change"])
    def withdraw(self, request, queryset):
        with transaction.atomic():
            for release in queryset.select_for_update():
                release.is_published, release.is_active = False, False
                release.save()
                audit(request.user, "release.withdraw", release)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(BetaApplication)
class BetaAdmin(AuditedAdmin):
    list_display = ["user", "device_model", "status", "created_at"]
    list_filter = ["status"]
    search_fields = ["user__username", "device_model"]
    readonly_fields = ["user", "consent", "created_at"]
    list_select_related = ["user"]
    actions = ["accept"]

    @admin.action(description="Принять заявки и предоставить роль Tester", permissions=["change"])
    def accept(self, request, queryset):
        with transaction.atomic():
            group = Group.objects.get(name="Tester")
            for application in queryset.select_for_update().select_related("user"):
                application.status = BetaApplication.Status.ACCEPTED
                application.save(update_fields=["status"])
                application.user.groups.add(group)
                audit(request.user, "beta.accept", application)

    def has_add_permission(self, request):
        return False
