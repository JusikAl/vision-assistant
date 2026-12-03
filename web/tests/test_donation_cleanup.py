"""Closing donation attempts abandoned on the FreedomPay page. Provider traffic is mocked."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

import httpx
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from donations import cleanup, freedompay
from donations.models import Donation
from tests.test_donations import FP, RESULT_URL, client_with, xml_response

Status = Donation.Status
LIFETIME = 3600


def status_reply(payment_status, secret=None):
    return lambda request: xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_amount": "1500",
                                         "pg_currency": "KZT", "pg_payment_status": payment_status},
                                        "get_status3.php", secret)


def unreachable(request):
    raise httpx.ConnectError("down", request=request)


@override_settings(**FP, FREEDOMPAY_PAYMENT_LIFETIME=LIFETIME)
class CloseStaleDonationsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.calls = []
        self.next_payment_id = 777001  # the first attempt matches status_reply()

    def attempt(self, minutes_old, status=Status.PENDING, payment_id=None):
        if payment_id is None:  # provider_payment_id is unique per provider
            payment_id, self.next_payment_id = str(self.next_payment_id), self.next_payment_id + 1
        donation = Donation.objects.create(amount=Decimal("1500"), status=status,
                                           provider_payment_id=payment_id, is_test=True)
        Donation.objects.filter(pk=donation.pk).update(  # created_at is auto_now_add
            created_at=timezone.now() - timedelta(minutes=minutes_old))
        return donation

    def run_cleanup(self, handler=None):
        def counted(request):
            self.calls.append(request.url.path)
            return (handler or status_reply("failed"))(request)

        with mock.patch("donations.views.FreedomPayClient", client_with(counted)):
            return cleanup.close_stale()

    def assertStatus(self, donation, status, reason=None):
        donation.refresh_from_db()
        self.assertEqual(donation.status, status)
        if reason is not None:
            self.assertEqual(donation.failure_reason, reason)

    def test_attempts_still_within_the_payment_lifetime_are_left_alone(self):
        fresh = self.attempt(minutes_old=30)
        just_expired = self.attempt(minutes_old=60 + 5)  # inside the 15-minute grace
        settled = [self.attempt(minutes_old=600, status=status) for status in
                   (Status.SUCCEEDED, Status.FAILED, Status.CANCELED)]
        summary = self.run_cleanup()
        self.assertEqual((summary.paid, summary.closed, summary.deferred), (0, 0, 0))
        self.assertEqual(self.calls, [])
        self.assertStatus(fresh, Status.PENDING)
        self.assertStatus(just_expired, Status.PENDING)
        for donation, status in zip(settled, (Status.SUCCEEDED, Status.FAILED, Status.CANCELED)):
            self.assertStatus(donation, status)

    def test_abandoned_attempt_is_checked_with_freedompay_then_closed(self):
        donation = self.attempt(minutes_old=90)
        summary = self.run_cleanup(status_reply("failed"))
        self.assertEqual(summary.closed, 1)
        self.assertEqual(self.calls, ["/get_status3.php"])
        self.assertStatus(donation, Status.CANCELED, "expired")
        self.assertEqual(donation.provider_status, "status:failed")

    def test_attempt_paid_without_a_notification_is_marked_paid_not_closed(self):
        donation = self.attempt(minutes_old=90)
        summary = self.run_cleanup(status_reply("success"))
        self.assertEqual((summary.paid, summary.closed), (1, 0))
        self.assertStatus(donation, Status.SUCCEEDED)
        self.assertIsNotNone(donation.paid_at)

    def test_forged_success_does_not_mark_paid(self):
        donation = self.attempt(minutes_old=90)
        summary = self.run_cleanup(status_reply("success", secret="attacker"))
        self.assertEqual(summary.paid, 0)
        donation.refresh_from_db()
        self.assertNotEqual(donation.status, Status.SUCCEEDED)

    def test_unreachable_provider_defers_until_the_give_up_limit(self):
        recent = self.attempt(minutes_old=90)
        ancient = self.attempt(minutes_old=60 + 15 + 24 * 60 + 5)
        summary = self.run_cleanup(unreachable)
        self.assertEqual((summary.closed, summary.deferred), (1, 1))
        self.assertStatus(recent, Status.PENDING)
        self.assertStatus(ancient, Status.CANCELED, "expired")

    def test_attempt_that_never_reached_freedompay_is_closed_without_a_call(self):
        donation = self.attempt(minutes_old=90, status=Status.CREATED, payment_id="")
        summary = self.run_cleanup()
        self.assertEqual(summary.closed, 1)
        self.assertEqual(self.calls, [])
        self.assertStatus(donation, Status.CANCELED, "expired")

    @override_settings(FREEDOMPAY_SECRET_KEY="")
    def test_without_provider_keys_attempts_are_closed_without_a_call(self):
        donation = self.attempt(minutes_old=90)
        self.run_cleanup()
        self.assertEqual(self.calls, [])
        self.assertStatus(donation, Status.CANCELED, "expired")

    def test_a_later_signed_notification_still_marks_a_closed_attempt_paid(self):
        donation = self.attempt(minutes_old=90)
        self.run_cleanup(status_reply("failed"))
        self.assertStatus(donation, Status.CANCELED)
        data = {"pg_order_id": str(donation.pk), "pg_payment_id": "777001", "pg_amount": "1500",
                "pg_currency": "KZT", "pg_result": "1", "pg_can_reject": "1", "pg_testing_mode": "1"}
        pairs = list(data.items()) + [("pg_salt", "callback-salt")]
        pairs.append(("pg_sig", freedompay.signature("result", pairs)))
        self.client.post(RESULT_URL, dict(pairs))
        self.assertStatus(donation, Status.SUCCEEDED)

    def test_one_run_checks_at_most_limit_attempts_oldest_first(self):
        oldest = self.attempt(minutes_old=300)
        newer = self.attempt(minutes_old=200)
        with mock.patch("donations.views.FreedomPayClient", client_with(status_reply("failed"))):
            summary = cleanup.close_stale(limit=1)
        self.assertEqual(summary.closed, 1)
        self.assertStatus(oldest, Status.CANCELED)
        self.assertStatus(newer, Status.PENDING)

    def test_management_command_reports_the_summary(self):
        self.attempt(minutes_old=90, status=Status.CREATED, payment_id="")
        out = StringIO()
        call_command("close_stale_donations", stdout=out)
        self.assertEqual(out.getvalue().strip(), "paid=0 closed=1 deferred=0")
