"""Demonstration of the card-payment flow: clearly labelled, no money, no card data, no records."""
import re
from unittest import mock

from django.core import signing
from django.test import TestCase, override_settings
from django.urls import reverse

from donations import demo
from donations.models import Donation

BANNER = "Это не настоящая оплата: деньги не списываются"
CARD_FIELD = re.compile(r'name="(card|pan|cvv|cvc|exp|card_number|cardholder)', re.I)


@override_settings(DONATION_DEMO_MODE=True, DONATION_MIN_KZT=100, DONATION_MAX_KZT=500000)
class DonationDemoTests(TestCase):
    def start(self, amount="1500"):
        return self.client.post(reverse("donations:demo_start"), {"amount": amount})

    def walk(self, outcome, amount="1500"):
        pay_url = self.start(amount)["Location"]
        result_url = self.client.post(pay_url, {"outcome": outcome})["Location"]
        return pay_url, self.client.get(result_url)

    def test_support_page_offers_a_labelled_demo_without_card_fields(self):
        response = self.client.get(reverse("support"))
        self.assertContains(response, "Демонстрация")
        self.assertContains(response, "Деньги не списываются, данные карты не запрашиваются")
        self.assertContains(response, f'action="{reverse("donations:demo_start")}"')
        self.assertNotRegex(response.content.decode(), CARD_FIELD)

    def test_full_walk_through_says_demo_everywhere_and_records_nothing(self):
        with mock.patch("donations.views.FreedomPayClient") as provider:
            pay_url, success = self.walk("success")
            _, failure = self.walk("failure")
        provider.assert_not_called()
        pay = self.client.get(pay_url)
        for page in (pay, success, failure):
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, BANNER)
            self.assertNotRegex(page.content.decode(), CARD_FIELD)
        self.assertContains(pay, "1500 ₸")
        self.assertContains(success, "банк подтвердил бы оплату")
        self.assertContains(failure, "банк отклонил бы оплату")
        for page in (success, failure):
            self.assertContains(page, "деньги не списаны, в базе ничего не записано")
            self.assertNotContains(page, "Спасибо за поддержку!</h1>")
        self.assertFalse(Donation.objects.exists())

    def test_invalid_amount_goes_back_with_a_message(self):
        response = self.start("5")
        self.assertRedirects(response, reverse("support") + "#project-support", fetch_redirect_response=False)
        self.assertFalse(Donation.objects.exists())

    def test_edited_or_expired_links_are_refused(self):
        pay_url = self.start()["Location"]
        token = pay_url.rstrip("/").rsplit("/", 1)[-1]
        forged = signing.dumps({"amount": 999999, "outcome": "success"}, salt="another-salt")
        for url in (reverse("donations:demo_pay", args=[token[:-2] + "xx"]),
                    reverse("donations:demo_result", args=[forged]),
                    reverse("donations:demo_result", args=[token])):  # pay token has no outcome
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), reverse("support") + "#project-support",
                                     fetch_redirect_response=False)
        with mock.patch.object(demo, "MAX_AGE", -1):
            self.assertRedirects(self.client.get(pay_url), reverse("support") + "#project-support",
                                 fetch_redirect_response=False)

    def test_unknown_outcome_is_rejected(self):
        pay_url = self.start()["Location"]
        self.assertEqual(self.client.post(pay_url, {"outcome": "refund"}).status_code, 400)

    def test_start_only_accepts_post(self):
        self.assertEqual(self.client.get(reverse("donations:demo_start")).status_code, 405)


@override_settings(DONATION_DEMO_MODE=False)
class DemoDisabledTests(TestCase):
    def test_demo_is_hidden_and_unreachable_by_default(self):
        self.assertNotContains(self.client.get(reverse("support")), "Демонстрация")
        token = signing.dumps({"amount": 1000}, salt=demo.SALT)
        self.assertEqual(self.client.post(reverse("donations:demo_start"), {"amount": "1000"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("donations:demo_pay", args=[token])).status_code, 404)
        result = signing.dumps({"amount": 1000, "outcome": "success"}, salt=demo.SALT)
        self.assertEqual(self.client.get(reverse("donations:demo_result", args=[result])).status_code, 404)
