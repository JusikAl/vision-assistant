import uuid

from django.db import models
from django.utils import timezone


class Donation(models.Model):
    """One voluntary donation attempt through an integrated payment provider.

    DonationAlerts is an external profile link: the site never sees those
    payments, so only providers with a server-side API are recorded here.
    DEMO rows come from the simulated payment (DONATION_DEMO_MODE, donations/demo.py):
    no money moved and no provider was called; they are always is_test.
    """

    class Provider(models.TextChoices):
        FREEDOMPAY = "freedompay", "FreedomPay"
        DEMO = "demo", "Демо-оплата (без денег)"

    class Status(models.TextChoices):
        CREATED = "created", "Создан"
        PENDING = "pending", "Ожидает оплаты"
        SUCCEEDED = "succeeded", "Оплачен"
        FAILED = "failed", "Не прошёл"
        CANCELED = "canceled", "Отменён"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=20, choices=Provider.choices, default=Provider.FREEDOMPAY)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="KZT")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CREATED, db_index=True)
    is_test = models.BooleanField("Тестовый платёж", default=True)
    provider_payment_id = models.CharField(max_length=64, blank=True)
    provider_status = models.CharField("Статус у провайдера", max_length=64, blank=True)
    failure_reason = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    status_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Пожертвование"
        verbose_name_plural = "Пожертвования"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="donation_amount_positive"),
            models.UniqueConstraint(fields=["provider", "provider_payment_id"],
                                    condition=~models.Q(provider_payment_id=""),
                                    name="donation_unique_provider_payment"),
        ]

    def __str__(self):
        return f"{self.get_provider_display()} · {self.amount} {self.currency} · {self.get_status_display()}"

    @property
    def is_final(self):
        return self.status == self.Status.SUCCEEDED

    def mark_succeeded(self):
        if self.status != self.Status.SUCCEEDED:
            self.status = self.Status.SUCCEEDED
            self.failure_reason = ""
            self.paid_at = timezone.now()

    def mark_unsuccessful(self, status, reason):
        """A confirmed success is never downgraded by a later failure signal."""
        if self.status != self.Status.SUCCEEDED:
            self.status = status
            self.failure_reason = reason[:120]
