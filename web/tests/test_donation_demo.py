"""Simulated payment: clearly labelled, no money, no card data, no provider; outcomes are stored as test donations."""
import re
from decimal import Decimal
from unittest import mock

from django.core import signing
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from donations import demo
from donations.models import Donation

BANNER = "Демо-режим: деньги не списываются."
CARD_FIELD = re.compile(r'name="(card|pan|cvv|cvc|exp|card_number|cardholder)', re.I)
SUPPORT = reverse("support") + "#project-support"


@override_settings(DONATION_DEMO_MODE=True, DONATION_MIN_KZT=100, DONATION_MAX_KZT=500000)
class DonationDemoTests(TestCase):
    def setUp(self):
        cache.clear()

    def start(self, amount="1500"):
        return self.client.post(reverse("donations:demo_start"), {"amount": amount})

    def walk(self, outcome, amount="1500"):
        pay_url = self.start(amount)["Location"]
        result_url = self.client.post(pay_url, {"outcome": outcome})["Location"]
        return pay_url, result_url, self.client.get(result_url)

    def test_support_page_offers_a_labelled_pay_button_next_to_donationalerts(self):
        response = self.client.get(reverse("support"))
        page = response.content.decode()
        self.assertContains(response, "Демо-режим: деньги не списываются")
        self.assertContains(response, f'action="{reverse("donations:demo_start")}"')
        self.assertContains(response, ">Оплатить</button>")
        self.assertLess(page.index('id="donation-da-title"'), page.index('id="donation-demo-title"'))
        self.assertNotRegex(page, CARD_FIELD)

    def test_successful_payment_is_recorded_as_a_test_donation(self):
        with mock.patch("donations.views.FreedomPayClient") as provider:
            pay_url = self.start("1500")["Location"]
            pay = self.client.get(pay_url)
            operation = re.search(r"DEMO-\d{8}-[0-9A-F]{8}", pay.content.decode())[0]
            response = self.client.post(pay_url, {"outcome": "success"})
            result = self.client.get(response["Location"])
        provider.assert_not_called()
        donation = Donation.objects.get()
        self.assertRedirects(response, reverse("donations:demo_result", args=[donation.pk]),
                             fetch_redirect_response=False)
        self.assertEqual((donation.provider, donation.status, donation.amount, donation.currency, donation.is_test),
                         (Donation.Provider.DEMO, Donation.Status.SUCCEEDED, Decimal(1500), "KZT", True))
        self.assertEqual(donation.provider_payment_id, operation)
        self.assertIsNotNone(donation.paid_at)
        for page in (pay, result):
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, BANNER)
            self.assertContains(page, operation)
            self.assertContains(page, "1500 ₸")
            self.assertNotRegex(page.content.decode(), CARD_FIELD)
        self.assertContains(pay, "Подтвердите оплату")
        self.assertContains(result, "Оплата прошла</h1>")
        self.assertContains(result, "Оплачен (демо)")
        self.assertNotContains(result, "Попробовать снова")

    def test_refusal_and_cancel_are_recorded_with_their_status(self):
        cases = {"failure": (Donation.Status.FAILED, "demo_declined", "Оплата не прошла</h1>"),
                 "cancel": (Donation.Status.CANCELED, "demo_canceled", "Оплата отменена</h1>")}
        for outcome, (status, reason, heading) in cases.items():
            with self.subTest(outcome=outcome):
                _, result_url, result = self.walk(outcome, "700")
                donation = Donation.objects.get(pk=result_url.rstrip("/").rsplit("/", 1)[-1])
                self.assertEqual((donation.status, donation.failure_reason, donation.paid_at),
                                 (status, reason, None))
                self.assertContains(result, heading)
                self.assertContains(result, BANNER)
                self.assertContains(result, "Попробовать снова")
        self.assertEqual(Donation.objects.filter(provider=Donation.Provider.DEMO).count(), 2)

    def test_one_operation_is_recorded_once(self):
        pay_url, result_url, _ = self.walk("success")
        again = self.client.post(pay_url, {"outcome": "failure"})
        back = self.client.get(pay_url)
        for response in (again, back):
            self.assertRedirects(response, result_url, fetch_redirect_response=False)
        self.assertEqual(Donation.objects.get().status, Donation.Status.SUCCEEDED)

    def test_invalid_amount_goes_back_with_a_message(self):
        self.assertRedirects(self.start("5"), SUPPORT, fetch_redirect_response=False)
        self.assertFalse(Donation.objects.exists())

    def test_edited_or_expired_links_are_refused(self):
        pay_url = self.start()["Location"]
        token = pay_url.rstrip("/").rsplit("/", 1)[-1]
        forged = signing.dumps({"amount": 999999, "operation": "DEMO-1"}, salt="another-salt")
        for url in (reverse("donations:demo_pay", args=[token[:-2] + "xx"]),
                    reverse("donations:demo_pay", args=[forged])):
            with self.subTest(url=url):
                self.assertRedirects(self.client.post(url, {"outcome": "success"}), SUPPORT,
                                     fetch_redirect_response=False)
        with mock.patch.object(demo, "MAX_AGE", -1):
            self.assertRedirects(self.client.get(pay_url), SUPPORT, fetch_redirect_response=False)
        self.assertFalse(Donation.objects.exists())

    def test_unknown_outcome_is_rejected(self):
        pay_url = self.start()["Location"]
        self.assertEqual(self.client.post(pay_url, {"outcome": "refund"}).status_code, 400)
        self.assertFalse(Donation.objects.exists())

    def test_start_only_accepts_post(self):
        self.assertEqual(self.client.get(reverse("donations:demo_start")).status_code, 405)

    def test_starts_are_throttled(self):
        with mock.patch.object(demo, "STARTS_PER_HOUR", 2):
            self.start(), self.start()
            self.assertRedirects(self.start(), SUPPORT, fetch_redirect_response=False)

    def test_demo_and_freedompay_pages_do_not_show_each_others_rows(self):
        _, result_url, _ = self.walk("success")
        demo_row = Donation.objects.get()
        real_row = Donation.objects.create(amount=Decimal(1000), status=Donation.Status.PENDING)
        with mock.patch("donations.views.FreedomPayClient") as provider:
            for url in (reverse("donations:status", args=[demo_row.pk]),
                        reverse("donations:freedompay_return", args=[demo_row.pk, "failure"]),
                        reverse("donations:demo_result", args=[real_row.pk])):
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 404)
        provider.assert_not_called()
        demo_row.refresh_from_db()
        self.assertEqual(demo_row.status, Donation.Status.SUCCEEDED)


@override_settings(DONATION_DEMO_MODE=False)
class DemoDisabledTests(TestCase):
    def test_demo_payment_is_hidden_and_unreachable(self):
        support = self.client.get(reverse("support"))
        self.assertNotContains(support, "Демо-режим")
        self.assertNotContains(support, reverse("donations:demo_start"))
        token = signing.dumps({"amount": 1000, "operation": demo.new_operation()}, salt=demo.SALT)
        row = Donation.objects.create(provider=Donation.Provider.DEMO, amount=Decimal(1000),
                                      status=Donation.Status.SUCCEEDED, provider_payment_id="DEMO-1")
        self.assertEqual(self.client.post(reverse("donations:demo_start"), {"amount": "1000"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("donations:demo_pay", args=[token])).status_code, 404)
        self.assertEqual(self.client.post(reverse("donations:demo_pay", args=[token]),
                                          {"outcome": "success"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("donations:demo_result", args=[row.pk])).status_code, 404)
        self.assertEqual(Donation.objects.count(), 1)
