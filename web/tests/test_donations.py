"""FreedomPay donations. All provider traffic is mocked: no real payments."""
import contextlib
import hashlib
import xml.etree.ElementTree as ET
from decimal import Decimal
from unittest import mock
from urllib.parse import parse_qsl

import httpx
from django.core.cache import cache
from django.db import transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from donations import freedompay
from donations.freedompay import FreedomPayClient
from donations.models import Donation

FP = dict(FREEDOMPAY_MERCHANT_ID="545454", FREEDOMPAY_SECRET_KEY="unit-test-secret",
          FREEDOMPAY_API_URL="https://api.freedompay.kz", FREEDOMPAY_TESTING_MODE=True,
          DONATIONS_PUBLIC_BASE_URL="https://navisense.example", DONATION_MIN_KZT=100, DONATION_MAX_KZT=500000)
RESULT_URL = "/support/donate/freedompay/result"
PAY_URL = "https://customer.freedompay.kz/pay.html?customer=abc"


def xml_response(fields, script, secret=None):
    pairs = [(k, str(v)) for k, v in fields.items()] + [("pg_salt", "salt123")]
    pairs.append(("pg_sig", freedompay.signature(script, pairs, secret)))
    body = "".join(f"<{k}>{v}</{k}>" for k, v in pairs)
    return httpx.Response(200, content=f'<?xml version="1.0" encoding="utf-8"?><response>{body}</response>'.encode())


def client_with(handler):
    return lambda: FreedomPayClient(transport=httpx.MockTransport(handler))


class SignatureTests(SimpleTestCase):
    def test_signature_matches_documented_algorithm(self):
        pairs = [("pg_order_id", "23"), ("pg_merchant_id", "1"), ("pg_amount", "25"), ("pg_salt", "molbulak"),
                 ("pg_description", "test")]
        expected = hashlib.md5("init_payment.php;25;test;1;23;molbulak;secret".encode()).hexdigest()
        self.assertEqual(freedompay.signature("init_payment.php", pairs, "secret"), expected)

    def test_nested_tags_are_signed_recursively_and_sig_is_ignored(self):
        pairs = [("b", [("y", "2"), ("x", "1")]), ("a", "0"), ("pg_sig", "ignored")]
        expected = hashlib.md5("s;0;1;2;k".encode()).hexdigest()
        self.assertEqual(freedompay.signature("s", pairs, "k"), expected)

    @override_settings(**FP)
    def test_verify_rejects_tampering_missing_salt_and_duplicates(self):
        pairs = freedompay.signed_pairs("result", {"pg_amount": "1000"})
        self.assertTrue(freedompay.verify("result", pairs))
        self.assertFalse(freedompay.verify("other", pairs))
        self.assertFalse(freedompay.verify("result", [(k, "9999" if k == "pg_amount" else v) for k, v in pairs]))
        self.assertFalse(freedompay.verify("result", [p for p in pairs if p[0] != "pg_sig"]))
        self.assertFalse(freedompay.verify("result", pairs + [("pg_sig", "0" * 32)]))

    def test_xml_with_entities_is_refused(self):
        with self.assertRaises(freedompay.FreedomPayError):
            freedompay.parse_xml(b'<!DOCTYPE r [<!ENTITY x "y">]><response>&x;</response>')


class NotConfiguredTests(TestCase):
    @override_settings(DONATIONALERTS_URL="https://www.donationalerts.com/r/project_owner",
                       FREEDOMPAY_MERCHANT_ID="", FREEDOMPAY_SECRET_KEY="", DONATIONS_PUBLIC_BASE_URL="")
    def test_donationalerts_keeps_working_without_freedompay(self):
        for name in ("landing", "support"):
            response = self.client.get(reverse(name))
            self.assertContains(response, 'href="https://www.donationalerts.com/r/project_owner"')
            # No card block and no promise of one until a provider is configured.
            self.assertNotContains(response, "FreedomPay")
            self.assertNotContains(response, "Пожертвовать картой")
            self.assertNotContains(response, 'name="amount"')
        response = self.client.post(reverse("donations:freedompay_start"), {"amount": "1000"})
        self.assertRedirects(response, reverse("support") + "#project-support", fetch_redirect_response=False)
        self.assertFalse(Donation.objects.exists())
        self.assertEqual(self.client.post(RESULT_URL, {"pg_order_id": "x"}).status_code, 503)

    @override_settings(**{**FP, "DONATIONS_PUBLIC_BASE_URL": "http://navisense.example"})
    def test_plain_http_public_url_keeps_provider_disabled(self):
        self.assertFalse(freedompay.is_configured())


@override_settings(**FP)
class FreedomPayFlowTests(TestCase):
    def setUp(self):
        cache.clear()

    def start(self, handler, amount="1500"):
        with mock.patch("donations.views.FreedomPayClient", client_with(handler)):
            return self.client.post(reverse("donations:freedompay_start"), {"amount": amount})

    def pending(self, amount="1500", payment_id="777001"):
        return Donation.objects.create(amount=Decimal(amount), status=Donation.Status.PENDING,
                                       provider_payment_id=payment_id, is_test=True)

    def notify(self, donation, secret=None, **fields):
        data = {"pg_order_id": str(donation.pk), "pg_payment_id": donation.provider_payment_id,
                "pg_amount": str(int(donation.amount)), "pg_currency": "KZT", "pg_result": "1",
                "pg_can_reject": "1", "pg_testing_mode": "1", **fields}
        pairs = [(k, v) for k, v in data.items()] + [("pg_salt", "callback-salt")]
        pairs.append(("pg_sig", freedompay.signature("result", pairs, secret)))
        return self.client.post(RESULT_URL, dict(pairs))

    def reply(self, response):
        pairs = freedompay.parse_xml(response.content)
        self.assertTrue(freedompay.verify("result", pairs))
        return freedompay.first(pairs, "pg_status")

    def test_page_offers_both_methods_with_voluntary_amount(self):
        response = self.client.get(reverse("support"))
        self.assertContains(response, "DonationAlerts")
        self.assertContains(response, 'action="/support/donate/freedompay/start/"')
        self.assertContains(response, 'name="amount"')
        self.assertContains(response, "Тестовый режим: реальные деньги не списываются.")

    def test_start_sends_signed_request_and_redirects_to_provider(self):
        seen = {}

        def handler(request):
            seen.update(path=request.url.path, pairs=parse_qsl(request.content.decode()))
            return xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_redirect_url": PAY_URL,
                                 "pg_redirect_url_type": "need data"}, "init_payment.php")

        response = self.start(handler)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], PAY_URL)
        self.assertEqual(seen["path"], "/init_payment.php")
        self.assertTrue(freedompay.verify("init_payment.php", seen["pairs"]))
        sent = dict(seen["pairs"])
        donation = Donation.objects.get()
        self.assertEqual((sent["pg_amount"], sent["pg_currency"], sent["pg_testing_mode"]), ("1500", "KZT", "1"))
        self.assertEqual(sent["pg_order_id"], str(donation.pk))
        self.assertEqual(sent["pg_result_url"], "https://navisense.example" + RESULT_URL)
        self.assertEqual((donation.status, donation.provider_payment_id), (Donation.Status.PENDING, "777001"))

    def test_invalid_amount_creates_nothing(self):
        for amount in ("0", "99", "500001", "abc", "-5"):
            self.start(lambda r: self.fail("provider must not be called"), amount)
        self.assertFalse(Donation.objects.exists())

    def test_unsigned_or_failed_init_marks_donation_failed(self):
        for handler in (lambda r: xml_response({"pg_status": "ok", "pg_payment_id": "1", "pg_redirect_url": PAY_URL},
                                               "init_payment.php", secret="forged"),
                        lambda r: httpx.Response(500),
                        lambda r: xml_response({"pg_status": "error", "pg_error_code": "101"}, "init_payment.php")):
            response = self.start(handler)
            self.assertRedirects(response, reverse("support") + "#project-support", fetch_redirect_response=False)
        self.assertEqual(Donation.objects.filter(status=Donation.Status.FAILED).count(), 3)

    def test_successful_payment_via_signed_notification(self):
        donation = self.pending()
        response = self.notify(donation)
        self.assertEqual(self.reply(response), "ok")
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.SUCCEEDED)
        self.assertIsNotNone(donation.paid_at)
        self.assertEqual(self.reply(self.notify(donation)), "ok")  # repeated delivery is idempotent
        self.assertEqual(self.reply(self.notify(donation, pg_result="0")), "ok")
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.SUCCEEDED)
        page = self.client.get(reverse("donations:status", args=[donation.pk]))
        self.assertContains(page, "Спасибо за поддержку!")

    def test_failed_payment_via_signed_notification(self):
        donation = self.pending()
        self.assertEqual(self.reply(self.notify(donation, pg_result="0")), "ok")
        donation.refresh_from_db()
        self.assertEqual((donation.status, donation.failure_reason), (Donation.Status.FAILED, "provider_failure"))
        self.assertContains(self.client.get(reverse("donations:status", args=[donation.pk])), "Платёж не прошёл")

    def test_canceled_payment_and_later_confirmed_success(self):
        donation = self.pending()
        status_reply = lambda r: xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_amount": "1500",
                                               "pg_currency": "KZT", "pg_payment_status": "incomplete"}, "get_status3.php")
        with mock.patch("donations.views.FreedomPayClient", client_with(status_reply)):
            response = self.client.get(reverse("donations:freedompay_return", args=[donation.pk, "failure"]))
        self.assertRedirects(response, reverse("donations:status", args=[donation.pk]), fetch_redirect_response=False)
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.CANCELED)
        self.assertContains(self.client.get(response["Location"]), "Платёж отменён")
        self.notify(donation)
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.SUCCEEDED)

    def test_browser_success_return_is_not_proof_without_provider_confirmation(self):
        donation = self.pending()
        forged = lambda r: xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_amount": "1500",
                                         "pg_currency": "KZT", "pg_payment_status": "success"}, "get_status3.php", "x")
        with mock.patch("donations.views.FreedomPayClient", client_with(forged)):
            self.client.get(reverse("donations:freedompay_return", args=[donation.pk, "success"]))
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.PENDING)
        Donation.objects.filter(pk=donation.pk).update(status_checked_at=None)
        genuine = lambda r: xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_amount": "1500",
                                          "pg_currency": "KZT", "pg_payment_status": "success"}, "get_status3.php")
        with mock.patch("donations.views.FreedomPayClient", client_with(genuine)):
            self.client.get(reverse("donations:freedompay_return", args=[donation.pk, "success"]))
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.SUCCEEDED)

    def test_status_is_fetched_before_the_row_is_locked(self):
        donation = self.pending()
        real_atomic, depth, seen = transaction.atomic, [], []

        @contextlib.contextmanager
        def tracking_atomic(*args, **kwargs):
            with real_atomic(*args, **kwargs):
                depth.append(1)
                try:
                    yield
                finally:
                    depth.pop()

        def reply(request):
            seen.append(len(depth))  # no transaction of the view is open
            return xml_response({"pg_status": "ok", "pg_payment_id": "777001", "pg_amount": "1500",
                                 "pg_currency": "KZT", "pg_payment_status": "success"}, "get_status3.php")

        with (mock.patch("donations.views.transaction.atomic", tracking_atomic),
              mock.patch("donations.views.FreedomPayClient", client_with(reply))):
            self.client.get(reverse("donations:status", args=[donation.pk]))
        self.assertEqual(seen, [0])
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.SUCCEEDED)

    def test_forged_or_unsigned_notifications_change_nothing(self):
        donation = self.pending()
        self.assertEqual(self.notify(donation, secret="attacker-secret").status_code, 400)
        unsigned = {"pg_order_id": str(donation.pk), "pg_payment_id": "777001", "pg_amount": "1500", "pg_result": "1"}
        self.assertEqual(self.client.post(RESULT_URL, unsigned).status_code, 400)
        # Signed for 1500, but the amount is changed afterwards.
        pairs = [("pg_order_id", str(donation.pk)), ("pg_payment_id", "777001"), ("pg_amount", "1500"),
                 ("pg_result", "1"), ("pg_salt", "s")]
        pairs.append(("pg_sig", freedompay.signature("result", pairs)))
        body = dict(pairs) | {"pg_amount": "15"}
        self.assertEqual(self.client.post(RESULT_URL, body).status_code, 400)
        self.assertEqual(self.client.get(RESULT_URL).status_code, 405)
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.Status.PENDING)

    def test_signed_notification_for_other_amount_or_mode_is_rejected(self):
        donation = self.pending()
        self.assertEqual(self.reply(self.notify(donation, pg_amount="15")), "rejected")
        donation.refresh_from_db()
        self.assertEqual((donation.status, donation.failure_reason), (Donation.Status.FAILED, "provider_data_mismatch"))
        other = self.pending(payment_id="777002")
        self.assertEqual(self.reply(self.notify(other, pg_testing_mode="0", pg_can_reject="0")), "error")
        other.refresh_from_db()
        self.assertNotEqual(other.status, Donation.Status.SUCCEEDED)

    def test_unknown_order_gets_signed_error(self):
        ghost = Donation(amount=Decimal("1500"), provider_payment_id="1")
        self.assertEqual(self.reply(self.notify(ghost)), "error")
        self.assertFalse(Donation.objects.exists())

    def test_reply_xml_is_signed_with_callback_script(self):
        pairs = freedompay.parse_xml(freedompay.reply_xml("result", "ok", "Accepted"))
        self.assertTrue(freedompay.verify("result", pairs))
        self.assertEqual(ET.fromstring(freedompay.reply_xml("result", "ok", "x")).tag, "response")
