"""Repeatable isolated dataset and browser checks; never seeds the working database."""
import json
import os
import secrets
import statistics
import time
from unittest import skipUnless
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from reports.importer import import_report
from reports.models import TestSession
from django.http import QueryDict
from analytics.exporting import export_bundle, serialize
from tools.browser_capture import BrowserCapture
from .tz17_helpers import json_file, schema2


@skipUnless(os.getenv("NAVISENSE_TZ19_PHASE") in {"before", "after"}, "Opt-in TZ19 browser audit")
@override_settings(DEBUG=True, SECURE_SSL_REDIRECT=False, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class ExtendedBrowserTests(StaticLiveServerTestCase):
    def wait_for(self, browser, expression, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if browser.evaluate(expression):
                return
            time.sleep(.1)
        self.fail("Browser condition timed out: " + expression)

    def test_extended_audit(self):
        phase = os.environ["NAVISENSE_TZ19_PHASE"]
        user = get_user_model().objects.create_superuser("tz19-qa", "qa@example.test", secrets.token_urlsafe(24))
        import_report(json_file(), user)
        for index in range(24):
            data = schema2(f"tz19-qa-{index}", frames=200 + index, tested_at=f"2026-11-{20+index%5:02d}T10:00:00+05:00")
            data["app"] = {"version_name": "QA-1", "version_code": 1 + index % 2}
            data["device"]["model"] = "QA Phone"
            data["metrics"].update({"confirmation_to_tts_ms": {"n": 10, "sum": 1000 + index * 10, "p50": 80, "p95": 140, "p99": 160},
                                    "oww_inference_ms": {"n": 10, "sum": 40}, "vosk_compute_ms": {"n": 10, "sum": 500}})
            import_report(json_file(data), user)
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        routes = {"overview": "/analytics/", "yolo": "/analytics/yolo/", "devices": "/analytics/devices/", "sessions": "/analytics/sessions/"}
        if phase == "after":
            routes.update({section: f"/analytics/{section}/" for section in ["depth", "safety", "scene", "tts", "wake-word", "asr", "vlm", "versions", "export"]})
        output = settings.BASE_DIR / "docs" / "screenshots" / "tz19" / phase
        output.mkdir(parents=True, exist_ok=True)
        checks = {"phase": phase, "dataset": "Isolated test DB: 1 real schema1 fixture + 24 schema2 QA reports, 2 builds of QA-1; no working database writes.", "measurements": {}}
        for name, path in routes.items():
            for _ in range(2):
                self.assertEqual(self.client.get(path).status_code, 200)
            timings, counts, sql_times = [], [], []
            for _ in range(7):
                with CaptureQueriesContext(connection) as queries:
                    start = time.perf_counter()
                    response = self.client.get(path)
                    timings.append((time.perf_counter()-start)*1000)
                counts.append(len(queries))
                sql_times.append(sum(float(q["time"])*1000 for q in queries))
            checks["measurements"][name] = {"median_ms": round(statistics.median(timings), 2), "queries": int(statistics.median(counts)), "sql_ms": round(statistics.median(sql_times), 2), "html_bytes": len(response.content)}
        if phase == "after":
            examples = settings.BASE_DIR / "docs" / "examples"
            examples.mkdir(exist_ok=True)
            bundle = export_bundle(TestSession.objects.filter(schema_version=1), "asr", QueryDict("section=asr&schema=1"))
            for output_format in ["json", "csv"]:
                (examples / ("tz19-asr." + output_format)).write_bytes(serialize(bundle, output_format))
            browser = BrowserCapture(settings.BASE_DIR, self.live_server_url, self.client.cookies[settings.SESSION_COOKIE_NAME].value, "tz19-" + secrets.token_hex(4))
            browser.output = output
            try:
                self.check_browser(browser, routes, checks)
            finally:
                browser.close()
        (output / "checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def check_browser(self, browser, routes, checks):
        extended = ["depth", "safety", "scene", "tts", "wake-word", "asr", "vlm", "versions", "export"]
        checks["responsive"] = {}
        for width in [320, 390, 768, 1440, 1920]:
            browser.viewport(width, 1000)
            checks["responsive"][str(width)] = {}
            for name in extended:
                browser.navigate(routes[name])
                self.wait_for(browser, "document.readyState==='complete' && typeof htmx!=='undefined'")
                has_charts = browser.evaluate("document.querySelectorAll('canvas').length>0")
                if has_charts:
                    self.wait_for(browser, "typeof Chart!=='undefined' && Object.keys(Chart.instances).length===document.querySelectorAll('canvas').length")
                result = browser.evaluate("({overflow:document.documentElement.scrollWidth>innerWidth+1,labels:Array.from(document.querySelectorAll('input:not([type=hidden]),select,textarea')).filter(e=>!e.labels?.length&&!e.getAttribute('aria-label')).length,duplicates:Array.from(document.querySelectorAll('[id]')).map(e=>e.id).filter((id,i,all)=>all.indexOf(id)!==i),instances:typeof Chart==='undefined'?0:Object.keys(Chart.instances).length,canvases:document.querySelectorAll('canvas').length,alternatives:document.querySelectorAll('.chart-card table').length,library:Array.from(document.scripts).filter(s=>s.src.includes('chart.umd')).length})")
                self.assertFalse(result["overflow"], (width, name))
                self.assertEqual(result["labels"], 0, (width, name))
                self.assertEqual(result["duplicates"], [], (width, name))
                self.assertEqual(result["instances"], result["canvases"])
                self.assertEqual(result["alternatives"], result["canvases"])
                self.assertEqual(result["library"], 1 if has_charts else 0)
                checks["responsive"][str(width)][name] = result
                if width in [390, 1440]:
                    browser.screenshot(("mobile-" if width == 390 else "desktop-") + name)
        browser.viewport(1440, 1000)
        browser.navigate(routes["tts"])
        self.wait_for(browser, "typeof Chart!=='undefined' && Object.keys(Chart.instances).length===document.querySelectorAll('canvas').length")
        browser.evaluate("window.__documentMarker='tz19';document.querySelector('.filter-panel').open=true;document.getElementById('id_device').value='missing';document.querySelector('form[hx-get] button').click();true")
        self.wait_for(browser, "location.search.includes('device=missing') && document.querySelectorAll('canvas').length===0")
        self.assertEqual(browser.evaluate("Object.keys(Chart.instances).length"), 0)
        self.assertTrue(browser.evaluate("document.getElementById('analytics-results').textContent.includes('Нет данных')"))
        self.wait_for(browser, "document.querySelector('[data-export-section=tts]').href.includes('device=missing') && document.querySelector('[data-analytics-section=asr]').href.includes('device=missing')")
        browser.screenshot("empty-tts")
        browser.evaluate("document.getElementById('id_device').value='';document.querySelector('form[hx-get] button').click();true")
        self.wait_for(browser, "location.search.includes('device=&') && document.querySelectorAll('canvas').length>0 && Object.keys(Chart.instances).length===document.querySelectorAll('canvas').length")
        self.assertEqual(browser.evaluate("window.__documentMarker"), "tz19")
        browser.evaluate("history.back();true")
        self.wait_for(browser, "location.search.includes('device=missing') && document.querySelector('.site-header')!==null && document.querySelectorAll('canvas').length===0")
        browser.evaluate("history.forward();true")
        self.wait_for(browser, "!location.search.includes('device=missing') && document.querySelector('.site-header')!==null && document.querySelectorAll('canvas').length>0")
        checks["htmx_same_document_filters_history_and_chart_cleanup"] = True
        browser.navigate(routes["versions"])
        browser.evaluate("document.getElementById('id_baseline').value='QA-1#1';document.querySelector('form[hx-get] button').click();true")
        self.wait_for(browser, "location.search.includes('baseline=QA-1%231') && document.querySelectorAll('#versions-region table').length>0")
        self.assertEqual(browser.evaluate("document.getElementById('id_baseline').value"), "QA-1#1")
        checks["version_selection_htmx"] = True
        for name in extended:
            browser.navigate(routes[name])
            browser.evaluate("NaviPreferences.set({theme:'dark',contrast:true});true")
            self.assertEqual(browser.evaluate("document.documentElement.dataset.bsTheme"), "dark")
            if name in ["tts", "versions", "depth"]:
                browser.screenshot("dark-" + name)
        checks["dark_theme_high_contrast_all_sections"] = True
        browser.viewport(320, 900)
        for name in ["tts", "versions", "export"]:
            browser.navigate(routes[name])
            browser.evaluate("NaviPreferences.set({text:'200',motion:true});true")
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), name)
            self.assertTrue(browser.evaluate("document.querySelector('.analytics-section-picker').getBoundingClientRect().height>0"), name)
            browser.evaluate("document.querySelector('.analytics-section-picker').open=true;true")
            self.assertTrue(browser.evaluate("document.querySelector('.analytics-section-picker a[data-analytics-section=depth]').getBoundingClientRect().height>0"), name)
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), name)
        browser.screenshot("text-200-versions", routes["versions"])
        checks["text_200_reduced_motion"] = True
        browser.evaluate("NaviPreferences.reset();true")
        browser.navigate(routes["tts"])
        browser.evaluate("document.querySelector('.mobile-sidebar-toggle').click();true")
        self.wait_for(browser, "document.getElementById('developer-sidebar').classList.contains('show')")
        browser.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
        browser.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
        self.assertTrue(browser.evaluate("document.getElementById('developer-sidebar').contains(document.activeElement)"))
        browser.screenshot("mobile-navigation")
        browser.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
        browser.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
        self.wait_for(browser, "!document.getElementById('developer-sidebar').classList.contains('show')")
        self.assertTrue(browser.evaluate("document.activeElement.matches('.mobile-sidebar-toggle')"))
        checks["offcanvas_keyboard_focus_and_escape"] = True
        # Browser JavaScript disabled: server-side form and navigation remain usable.
        browser.call("Emulation.setScriptExecutionDisabled", {"value": True})
        browser.call("Page.navigate", {"url": self.live_server_url + routes["tts"] + "?device=missing"})
        self.wait_for(browser, "document.readyState==='complete' && location.search==='?device=missing'")
        self.assertIn("Нет данных", browser.evaluate("document.body.textContent"))
        self.assertEqual(browser.evaluate("document.querySelector('form[method=get]').getAttribute('action')"), None)
        checks["plain_get_without_javascript"] = True
        browser.call("Emulation.setScriptExecutionDisabled", {"value": False})
        browser.navigate(routes["tts"])
        self.wait_for(browser, "typeof Chart!=='undefined' && Object.keys(Chart.instances).length>0")
        browser.evaluate("window.__fetch=window.fetch;window.fetch=(url,options)=>String(url).includes('/analytics/data/')?Promise.reject(new Error('QA chart fetch failure')):window.__fetch(url,options);document.querySelector('.filter-panel').open=true;document.querySelector('form[hx-get] button').click();true")
        self.wait_for(browser, "document.getElementById('analytics-results').textContent.includes('Графики недоступны')")
        self.assertGreater(browser.evaluate("document.querySelectorAll('.chart-card table tbody tr').length"), 0)
        browser.screenshot("chart-error-tables-available")
        checks["chart_fetch_error_keeps_html_alternatives"] = True
