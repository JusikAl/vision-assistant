import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse


def policy(response):
    return dict(part.strip().split(" ", 1) for part in response["Content-Security-Policy"].split(";"))


class ContentSecurityPolicyTests(TestCase):
    def test_pages_allow_only_same_origin_scripts_and_styles(self):
        response = self.client.get(reverse("login"))
        csp = policy(response)
        self.assertEqual(csp["script-src"], "'self'")
        self.assertEqual(csp["style-src"], "'self'")
        self.assertEqual(csp["object-src"], "'none'")
        self.assertEqual(csp["frame-ancestors"], "'none'")
        self.assertEqual(csp["form-action"], "'self'")

    @override_settings(FREEDOMPAY_MERCHANT_ID="545454", FREEDOMPAY_SECRET_KEY="unit-test-secret",
                       FREEDOMPAY_API_URL="https://api.freedompay.kz",
                       DONATIONS_PUBLIC_BASE_URL="https://navisense.example")
    def test_pages_with_the_donation_form_may_redirect_to_the_payment_page(self):
        for name in ("landing", "support"):
            with self.subTest(page=name):
                csp = policy(self.client.get(reverse(name)))
                self.assertEqual(csp["form-action"], "'self' https:")
                self.assertEqual(csp["script-src"], "'self'")

    @override_settings(FREEDOMPAY_MERCHANT_ID="", FREEDOMPAY_SECRET_KEY="")
    def test_without_a_payment_provider_forms_stay_on_this_site(self):
        for name in ("landing", "support"):
            with self.subTest(page=name):
                self.assertEqual(policy(self.client.get(reverse(name)))["form-action"], "'self'")

    def test_admin_keeps_its_inline_style_block(self):
        csp = policy(self.client.get("/admin/login/"))
        self.assertEqual(csp["style-src"], "'self' 'unsafe-inline'")
        self.assertEqual(csp["script-src"], "'self'")


class TemplatesHaveNothingInlineTests(TestCase):
    """CSP would silently drop these, so they must not appear in templates."""

    INLINE = re.compile(r"""\sstyle\s*=|\son[a-z]+\s*=|<style[\s>]|<script(?![^>]*\ssrc=)[^>]*>|javascript:""", re.I)

    def test_no_inline_styles_scripts_or_handlers(self):
        root = Path(settings.BASE_DIR)
        templates = [path for folder in [root / "templates", *root.glob("*/templates")]
                     for path in folder.rglob("*.html")]
        self.assertTrue(templates)
        found = [f"{path.relative_to(root)}: {match.group(0)!r}" for path in templates
                 for match in self.INLINE.finditer(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])
