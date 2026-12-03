"""Close donation attempts that were abandoned on the FreedomPay page.

FreedomPay keeps a payment page open for pg_lifetime (FREEDOMPAY_PAYMENT_LIFETIME).
An attempt still "created"/"pending" well after that was almost certainly left
unpaid, but it is checked with get_status3 first: a signed "success" marks it
paid. Any other answer closes it as "canceled" with the reason "expired".

Closing never loses a payment: a signed Result URL notification that arrives
later still marks the donation paid (Donation.mark_succeeded), and so does the
browser's return to the site, which asks get_status3 again.

Run by `manage.py close_stale_donations` (see tools/register_donation_cleanup.ps1).
"""
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import freedompay
from .models import Donation
from .views import OPEN, apply_status, fetch_status

log = logging.getLogger(__name__)
Status = Donation.Status

GRACE = timedelta(minutes=15)  # Room for a late notification after the page expired.
GIVE_UP = timedelta(days=1)  # FreedomPay keeps failing to answer: close anyway.
BATCH = 50  # Each check may wait FREEDOMPAY_TIMEOUT_SECONDS; keep one run short.


@dataclass
class Summary:
    paid: int = 0
    closed: int = 0
    deferred: int = 0

    def __str__(self):
        return f"paid={self.paid} closed={self.closed} deferred={self.deferred}"


def stale_before(now):
    return now - timedelta(seconds=settings.FREEDOMPAY_PAYMENT_LIFETIME) - GRACE


def close_stale(now=None, limit=BATCH):
    now = now or timezone.now()
    cutoff = stale_before(now)
    summary = Summary()
    stale = (Donation.objects.filter(provider=Donation.Provider.FREEDOMPAY, status__in=OPEN, created_at__lt=cutoff)
             .order_by("created_at").values_list("pk", flat=True)[:limit])
    for pk in list(stale):
        snapshot = Donation.objects.filter(pk=pk).first()
        if snapshot is None or snapshot.status not in OPEN:
            continue
        can_ask = bool(snapshot.provider_payment_id) and freedompay.is_configured()
        # The HTTP call happens without a row lock, like on the status page.
        pairs = fetch_status(snapshot) if can_ask else None
        with transaction.atomic():
            donation = Donation.objects.select_for_update().filter(pk=pk).first()
            if donation is None or donation.status not in OPEN:
                continue  # A notification settled it meanwhile.
            apply_status(donation, pairs)
            if donation.status == Status.SUCCEEDED:
                summary.paid += 1
                log.info("Stale donation %s confirmed as paid by FreedomPay", pk)
                continue
            # pairs: FreedomPay answered, and not with a confirmed success for this order.
            if pairs or not can_ask or donation.created_at < cutoff - GIVE_UP:
                donation.mark_unsuccessful(Status.CANCELED, "expired")
                donation.save()
                summary.closed += 1
                log.info("Closed abandoned donation %s (%s)", pk, donation.provider_status or "no provider status")
            else:
                summary.deferred += 1  # Unreachable or checked seconds ago: try on the next run.
    return summary
