from django.contrib.auth.models import Permission
from django.test import override_settings
from django.urls import reverse
from analytics.registry import SECTIONS
from reports.importer import import_report
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role, schema2


class ExtendedViewTests(PlatformTestCase):
    def test_overview_counters_remain_separate_for_mixed_schemas(self):
        import_report(json_file(), self.user)
        data = schema2()
        data["counters"] = {"commands_recognized": 500}
        import_report(json_file(data), self.user)
        response = self.client.get(reverse("analytics"))
        rows = response.context["schema_stats"]
        self.assertEqual([(r["schema_version"], r["commands"]) for r in rows], [(1, 8), (2, 500)])
        self.assertContains(response, "Показатели по схемам отчётов")
        self.assertNotContains(response, ">508<")

    def test_analytics_and_community_do_not_call_ai_services(self):
        from unittest.mock import patch
        with patch("httpx.Client.request", side_effect=AssertionError("AI/network must not be called")):
            for section in SECTIONS:
                self.assertEqual(self.client.get(f"/analytics/{section}/").status_code, 200)
            for name in ["analytics", "version_comparison", "analytics_export", "community:index"]:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def setUp(self):
        super().setUp()
        role(self.user, "Developer")

    def test_all_pages_and_chart_endpoints_render_with_correct_permissions(self):
        import_report(json_file(), self.user)
        import_report(json_file(schema2()), self.user)
        for section in SECTIONS:
            response = self.client.get(f"/analytics/{section}/")
            self.assertEqual(response.status_code, 200, section)
            self.assertContains(response, SECTIONS[section][0])
            self.assertContains(response, "id=\"extended-region\"")
            self.assertNotContains(response, "student@example.test")
            endpoint = self.client.get(reverse("telemetry_data"), {"section": section})
            self.assertEqual(endpoint.status_code, 200)
            self.assertIn("charts", endpoint.json())
        for page in ["version_comparison", "analytics_export"]:
            self.assertEqual(self.client.get(reverse(page)).status_code, 200)

    def test_unsupported_sources_have_no_canvases_and_explain_future_contract(self):
        import_report(json_file(), self.user)
        for section in ["depth", "scene", "vlm"]:
            response = self.client.get(f"/analytics/{section}/")
            self.assertNotContains(response, "<canvas")
            self.assertContains(response, "Нет данных")
            self.assertContains(response, "ТЗ №21")

    def test_filters_full_get_partial_and_history_restore(self):
        import_report(json_file(schema2()), self.user)
        for section in SECTIONS:
            path = f"/analytics/{section}/"
            response = self.client.get(path, {"device": "missing"}, HTTP_HX_REQUEST="true")
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "<!doctype")
            self.assertContains(response, 'value="missing"')
            restored = self.client.get(path, HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true")
            self.assertContains(restored, "<!doctype html>")
            self.assertIn("HX-History-Restore-Request", restored["Vary"])
        self.assertEqual(self.client.get(reverse("analytics_export"), HTTP_HX_REQUEST="true").status_code, 200)

    def test_invalid_dates_and_schema_show_errors_and_chart_400(self):
        for params in [{"start": "invalid"}, {"start": "2026-12-01", "end": "2026-01-01"}, {"schema": "999"}]:
            self.assertContains(self.client.get("/analytics/tts/", params), "Проверьте")
            self.assertEqual(self.client.get(reverse("telemetry_data"), {**params, "section": "tts"}).status_code, 400)
        self.assertEqual(self.client.get(reverse("telemetry_data"), {"section": "unknown"}).status_code, 400)

    def test_sidebar_preserves_compatible_filters_and_drops_irrelevant_parameters(self):
        response = self.client.get("/analytics/tts/", {"device": "Phone", "app": "v1", "page": 2, "sort": "frames", "baseline": "secret"})
        links = {item["key"]: item["url"] for item in response.context["analytics_navigation"]}
        self.assertIn("device=Phone", links["asr"])
        self.assertIn("app=v1", links["asr"])
        self.assertNotIn("app=", links["versions"])
        self.assertTrue(all("baseline=" not in url and "page=" not in url and "sort=" not in url for url in links.values()))

    def test_denied_roles_and_guest_cannot_read_html_charts_or_exports(self):
        paths = [f"/analytics/{section}/" for section in SECTIONS] + [reverse("version_comparison"), reverse("analytics_export"), reverse("telemetry_data")+"?section=tts", reverse("analytics_export")+"?download=1&section=tts&format=json"]
        self.client.force_login(self.other)
        for group in ["Tester", "User"]:
            role(self.other, group)
            for path in paths:
                self.assertEqual(self.client.get(path).status_code, 403, (group, path))
        self.client.logout()
        for path in paths:
            self.assertEqual(self.client.get(path).status_code, 302)

    def test_permission_without_global_visibility_only_sees_own_snapshots(self):
        self.user.groups.clear()
        self.user.user_permissions.add(Permission.objects.get(codename="view_analytics"))
        own = schema2("own")
        own["device"]["model"] = "Own Phone"
        hidden = schema2("hidden")
        hidden["device"]["model"] = "Private Phone"
        hidden["app"]["version_name"] = "Private Version"
        import_report(json_file(own), self.user)
        import_report(json_file(hidden), self.other)
        response = self.client.get("/analytics/tts/")
        self.assertEqual(response.context["session_count"], 1)
        self.assertNotContains(response, "Private Phone")
        response = self.client.get(reverse("version_comparison"))
        self.assertNotContains(response, "Private Version")

    def test_session_table_paginates_without_n_plus_one(self):
        for index in range(22):
            data = schema2(str(index))
            data["metrics"] = {"confirmation_to_tts_ms": {"n": 10, "sum": 100, "p50": 8, "p95": 14}}
            import_report(json_file(data), self.user)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get("/analytics/tts/")
        self.assertEqual(len(response.context["page_obj"]), 20)
        self.assertLessEqual(len(queries), 16)
        self.assertContains(response, "Следующая")
        self.assertEqual(len(self.client.get("/analytics/tts/?page=2").context["page_obj"]), 2)
