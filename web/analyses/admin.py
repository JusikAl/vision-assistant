from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from core.admin import AuditedAdmin
from .models import Analysis, Detection, UploadedImage, VLMResult


@admin.register(UploadedImage)
class ImageAdmin(AuditedAdmin):
    list_display = ["title", "user", "width", "height", "uploaded_at"]
    readonly_fields = ["user", "private_preview", "filename", "file_size", "width", "height", "uploaded_at"]
    exclude = ["image"]

    @admin.display(description="Приватное изображение")
    def private_preview(self, obj):
        return format_html('<a href="{}">Открыть изображение</a>', reverse("image_file", args=[obj.pk]))

    def has_add_permission(self, request):
        return False


class DetectionInline(admin.TabularInline):
    model = Detection
    extra = 0
    readonly_fields = ["class_name", "confidence", "x1", "y1", "x2", "y2"]
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class VLMInline(admin.StackedInline):
    model = VLMResult
    extra = 0
    readonly_fields = ["description", "processing_ms", "created_at"]
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Analysis)
class AnalysisAdmin(AuditedAdmin):
    list_display = ["id", "user", "model_type", "status", "is_public", "created_at"]
    list_filter = ["model_type", "status", "is_public"]
    readonly_fields = ["user", "image", "model_type", "model_version", "status", "processing_ms", "image_width", "image_height", "question", "error", "created_at"]
    inlines = [DetectionInline, VLMInline]

    def has_add_permission(self, request):
        return False
