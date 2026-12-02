from django.contrib import admin

from .models import Donation


@admin.register(Donation)
class DonationAdmin(admin.ModelAdmin):
    """Read-only history: rows change only through verified provider signals."""
    list_display = ["created_at", "provider", "amount", "currency", "status", "is_test", "provider_payment_id"]
    list_filter = ["provider", "status", "is_test"]
    search_fields = ["id", "provider_payment_id"]
    readonly_fields = [field.name for field in Donation._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
