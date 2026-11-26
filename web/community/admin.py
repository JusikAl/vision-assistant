from django.contrib import admin
from core.admin import AuditedAdmin
from core.models import audit
from .models import Comment, ContentReport, Post, Reaction


@admin.register(Post)
class PostAdmin(AuditedAdmin):
    list_display = ["title", "author", "category", "is_pinned", "is_hidden", "created_at"]
    list_filter = ["category", "is_pinned", "is_hidden"]
    search_fields = ["title", "body", "author__username"]
    readonly_fields = ["created_at", "updated_at"]
    list_select_related = ["author"]
    actions = ["hide_posts"]

    @admin.action(description="Скрыть выбранные публикации", permissions=["change"])
    def hide_posts(self, request, queryset):
        for item in queryset:
            item.is_hidden = True
            item.save(update_fields=["is_hidden", "updated_at"])
            audit(request.user, "community.moderate", item)


@admin.register(Comment)
class CommentAdmin(AuditedAdmin):
    list_display = ["id", "post", "author", "is_hidden", "created_at"]
    list_filter = ["is_hidden"]
    search_fields = ["body", "author__username"]
    readonly_fields = ["created_at"]
    list_select_related = ["post", "author"]


@admin.register(ContentReport)
class ContentReportAdmin(AuditedAdmin):
    list_display = ["id", "post", "reporter", "resolved", "created_at"]
    list_filter = ["resolved"]
    search_fields = ["reason", "post__title"]
    readonly_fields = ["created_at"]
    list_select_related = ["post", "reporter"]


@admin.register(Reaction)
class ReactionAdmin(AuditedAdmin):
    list_display = ["post", "user"]
    search_fields = ["post__title", "user__username"]
    list_select_related = ["post", "user"]
