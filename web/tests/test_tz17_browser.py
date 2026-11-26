"""Opt-in installed Chromium checks, using an isolated Django test database only."""
import json
import os
from pathlib import Path
import secrets
import time
from unittest import skipUnless
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from accounts.models import User
from community.models import Post
from feedback.models import FeatureRequest
from reports.importer import import_report
from tools.browser_capture import BrowserCapture
from .tz17_helpers import json_file, role


@skipUnless(os.getenv("NAVISENSE_BROWSER_QA") == "1", "Opt-in local browser QA")
@override_settings(DEBUG=True, SECURE_SSL_REDIRECT=False, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class BrowserQATests(StaticLiveServerTestCase):
    def wait_for(self, browser, expression, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if browser.evaluate(expression):
                return
            time.sleep(.1)
        self.fail("Browser condition timed out: " + expression)

    def test_charts_htmx_forms_keyboard_and_responsive_layout(self):
        user = User.objects.create_user(username="qa-developer", email="qa@example.test", password=secrets.token_urlsafe(24))
        role(user, "Developer")
        report = import_report(json_file(), user)
        post = Post.objects.create(author=user, title="Обсуждение экспорта диагностики", body="Тестовая запись из изолированной базы браузерной проверки.")
        feature = FeatureRequest.objects.create(author=user, title="Улучшение диагностики", description="Тестовая запись из изолированной базы.")
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        browser = BrowserCapture(settings.BASE_DIR, self.live_server_url, self.client.cookies[settings.SESSION_COOKIE_NAME].value, "tz17-" + secrets.token_hex(4))
        output = settings.BASE_DIR / "docs" / "screenshots" / "tz17"
        output.mkdir(parents=True, exist_ok=True)
        browser.output = output
        results = {}
        try:
            browser.navigate("/analytics/")
            self.wait_for(browser, "typeof Chart !== 'undefined' && Object.keys(Chart.instances).length === document.querySelectorAll('canvas').length && Object.keys(Chart.instances).length > 0")
            results["initial_charts"] = browser.evaluate("Object.keys(Chart.instances).length")
            browser.screenshot("overview")
            browser.evaluate("document.querySelector('details').open=true; document.getElementById('id_app').value='missing-version'; document.querySelector('form[hx-get] button').click(); true")
            self.wait_for(browser, "document.querySelectorAll('#analytics-results canvas').length === 0 && Object.keys(Chart.instances).length === 0")
            browser.evaluate("document.getElementById('id_app').value=''; document.querySelector('form[hx-get] button').click(); true")
            self.wait_for(browser, "Object.keys(Chart.instances).length > 0 && Object.keys(Chart.instances).length === document.querySelectorAll('canvas').length")
            results["chart_destroy_and_reinitialize"] = True
            browser.screenshot("yolo", "/analytics/yolo/")
            browser.screenshot("devices", "/analytics/devices/")
            browser.screenshot("sessions", "/analytics/sessions/")
            browser.screenshot("report", f"/reports/{report.pk}/")
            browser.screenshot("community", "/community/")
            browser.navigate(f"/community/posts/{post.pk}/")
            browser.evaluate("document.querySelector('form[hx-post] button').focus(); document.querySelector('form[hx-post] button').click(); true")
            self.wait_for(browser, "document.querySelector('[id^=reaction] button')?.getAttribute('aria-pressed') === 'true'")
            self.wait_for(browser, "document.activeElement === document.querySelector('[id^=reaction] button')")
            results["reaction_csrf_and_focus"] = True
            browser.evaluate("document.getElementById('id_body').value='Комментарий через HTMX'; document.querySelector('form[hx-target=\"#post-content\"] button').click(); true")
            self.wait_for(browser, "document.querySelector('.comment-row')?.textContent.includes('Комментарий через HTMX')")
            results["comment_htmx"] = True
            browser.screenshot("post")
            browser.navigate(f"/features/{feature.pk}/")
            browser.evaluate("document.querySelector('[id^=feature-vote] button').click(); true")
            self.wait_for(browser, "document.querySelector('[id^=feature-vote] button')?.getAttribute('aria-pressed') === 'true'")
            results["vote_htmx"] = True
            browser.screenshot("feature")
            browser.screenshot("bug-form", "/bugs/create/")
            browser.screenshot("beta", "/beta/")
            browser.navigate("/reports/import/")
            # Real installed browser multipart/CSRF request with the real fixture.
            from .tz17_helpers import mobile_report
            serialized = json.dumps(json.dumps(mobile_report()), ensure_ascii=True)
            browser.evaluate("const dt = new DataTransfer(); dt.items.add(new File([" + serialized + "], 'report.json', {type:'application/json'})); document.getElementById('id_report').files=dt.files; document.getElementById('id_consent').checked=true; document.querySelector('#import-result button').click(); true")
            self.wait_for(browser, "document.querySelector('#import-result').textContent.includes('уже импортирован')")
            results["multipart_duplicate_validation"] = True
            browser.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
            browser.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
            results["keyboard_focus"] = browser.evaluate("document.activeElement !== document.body && getComputedStyle(document.activeElement).outlineStyle !== 'none'")
            self.assertTrue(results["keyboard_focus"])
            browser.viewport(390, 844)
            browser.navigate("/community/")
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
            browser.screenshot("mobile-community")
            browser.navigate("/analytics/")
            self.wait_for(browser, "Object.keys(Chart.instances).length > 0")
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
            browser.screenshot("mobile-overview")
            results["mobile_390_no_horizontal_page_overflow"] = True
            results["missing_labels"] = browser.evaluate("Array.from(document.querySelectorAll('input:not([type=hidden]),select,textarea')).filter(e=>!e.labels?.length && !e.getAttribute('aria-label')).length")
            self.assertEqual(results["missing_labels"], 0)
            browser.evaluate("document.querySelector('details').open=true; document.getElementById('id_q').focus(); true")
            browser.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
            browser.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
            results["contrast_ratios"] = browser.evaluate("""(() => {
              const luma = color => {
                const rgb = color.match(/[0-9.]+/g).slice(0,3).map(v => Number(v)/255).map(v => v<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
                return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722;
              };
              const contrast = (a,b) => {const x=luma(a),y=luma(b); return Math.round((Math.max(x,y)+.05)/(Math.min(x,y)+.05)*100)/100;};
              const body=getComputedStyle(document.body), panel=getComputedStyle(document.querySelector('.panel'));
              const muted=getComputedStyle(document.querySelector('.stat-card span')), primary=getComputedStyle(document.querySelector('.btn-primary'));
              const focused=getComputedStyle(document.activeElement), input=getComputedStyle(document.getElementById('id_q'));
              return {body:contrast(body.color,body.backgroundColor),muted:contrast(muted.color,panel.backgroundColor),primary:contrast(primary.color,primary.backgroundColor),focus:contrast(focused.outlineColor,panel.backgroundColor),input_boundary:contrast(input.borderTopColor,input.backgroundColor)};
            })()""")
            for pair, ratio in results["contrast_ratios"].items():
                self.assertGreaterEqual(ratio, 3 if pair in {"focus", "input_boundary"} else 4.5, pair)
            results["source"] = "Isolated PostgreSQL test database; real schema 1 report fixture; social records are test-only."
        finally:
            browser.close()
        (output / "checks.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
