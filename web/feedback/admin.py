from django.contrib import admin
from core.admin import AuditedAdmin
from .models import BugComment, BugReport, BugStatusHistory, FeatureComment, FeatureRequest, FeatureVote


@admin.register(BugReport)
class BugAdmin(AuditedAdmin):
    list_display = ["title", "author", "status", "priority", "assigned_to", "is_private", "created_at"]
    list_filter = ["status", "priority", "is_private", "category"]
    search_fields = ["title", "description", "app_version", "device_model"]
    readonly_fields = ["author", "created_at", "updated_at", "session"]
    list_select_related = ["author", "assigned_to"]

    def save_model(self, request, obj, form, change):
        previous = BugReport.objects.get(pk=obj.pk).status if change else ""
        if not change:
            obj.author = request.user
        super().save_model(request, obj, form, change)
        if previous != obj.status:
            BugStatusHistory.objects.create(bug=obj, actor=request.user, old_status=previous, new_status=obj.status)


@admin.register(FeatureRequest)
class FeatureAdmin(AuditedAdmin):
    list_display = ["title", "author", "status", "created_at"]
    list_filter = ["status"]
    search_fields = ["title", "description"]
    readonly_fields = ["created_at", "updated_at"]
    list_select_related = ["author"]


@admin.register(BugStatusHistory)
class HistoryAdmin(admin.ModelAdmin):
    list_display = ["bug", "actor", "old_status", "new_status", "created_at"]
    list_filter = ["new_status"]
    search_fields = ["bug__title"]
    list_select_related = ["bug", "actor"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class FeedbackCommentAdmin(AuditedAdmin):
    list_display = ["id", "author", "created_at"]
    search_fields = ["body", "author__username"]
    readonly_fields = ["created_at"]
    list_select_related = ["author"]


admin.site.register(BugComment, FeedbackCommentAdmin)
admin.site.register(FeatureComment, FeedbackCommentAdmin)


@admin.register(FeatureVote)
class VoteAdmin(AuditedAdmin):
    list_display = ["feature", "user"]
    search_fields = ["feature__title", "user__username"]
    list_select_related = ["feature", "user"]
