from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.context_processors import project


class DonationURLTests(SimpleTestCase):
    def configured_url(self, value):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        with override_settings(DONATIONALERTS_URL=value):
            return project(request)["donationalerts_url"]

    def test_only_configured_official_https_profile_links_are_enabled(self):
        for url in ("https://www.donationalerts.com/r/project_owner",
                    "https://donationalerts.com/r/project-owner/",
                    "https://www.donationalerts.com:443/r/project.owner"):
            with self.subTest(url=url):
                self.assertEqual(self.configured_url("  " + url + "  "), url)

    def test_missing_unsafe_or_unrelated_urls_never_become_active(self):
        for url in ("", "   ", "not a URL", "javascript:alert(1)",
                    "http://www.donationalerts.com/r/project_owner",
                    "https://example.com/r/project_owner",
                    "https://www.donationalerts.com.evil.example/r/project_owner",
                    "https://evil.example@www.donationalerts.com/r/project_owner",
                    "https://www.donationalerts.com:8443/r/project_owner",
                    "https://www.donationalerts.com/", "https://www.donationalerts.com/r/",
                    "https://www.donationalerts.com/r/..",
                    "https://www.donationalerts.com/r/project_owner/other",
                    "https://www.donationalerts.com/r/project_owner?redirect=https://example.com",
                    "https://www.donationalerts.com/r/project_owner#other"):
            with self.subTest(url=url):
                self.assertEqual(self.configured_url(url), "")


class SupportBlockTests(TestCase):
    @override_settings(DONATIONALERTS_URL="")
    def test_landing_shows_voluntary_support_without_an_active_payment_link(self):
        response = self.client.get(reverse("landing"))
        self.assertContains(response, 'id="project-support"')
        self.assertContains(response, 'href="/#project-support"')
        self.assertContains(response, "Поддержать AI Navigation Assistant")
        self.assertContains(response, "Все функции AI Navigation Assistant остаются бесплатными.")
        self.assertContains(response, "добровольное пожертвование через DonationAlerts")
        self.assertContains(response, '<button class="btn btn-primary" type="button" disabled '
                            'aria-describedby="donation-details">Поддержать проект</button>', html=True)
        self.assertNotContains(response, 'href="https://www.donationalerts.com')

    @override_settings(DONATIONALERTS_URL="https://www.donationalerts.com/r/project_owner")
    def test_configured_link_is_keyboard_accessible_and_opens_safely(self):
        response = self.client.get(reverse("landing"))
        self.assertContains(response, '<a class="btn btn-primary" '
                            'href="https://www.donationalerts.com/r/project_owner" target="_blank" '
                            'rel="noopener noreferrer" aria-label="Поддержать проект через DonationAlerts" '
                            'aria-describedby="donation-details">Поддержать проект</a>', html=True)
        self.assertContains(response, 'aria-labelledby="support-title"')
        self.assertContains(response, 'id="donation-details"')
        self.assertNotContains(response, 'disabled aria-describedby="donation-details"')

    @override_settings(DONATIONALERTS_URL="https://example.com/r/someone")
    def test_invalid_configuration_keeps_landing_available_and_button_disabled(self):
        response = self.client.get(reverse("landing"))
        self.assertContains(response, "Ссылка для поддержки через DonationAlerts скоро появится.")
        self.assertNotContains(response, "https://example.com")
