from django.contrib.auth.models import Permission
from django.urls import reverse
from analytics.telemetry import charts, device_rows, metric_aggregates, statistics
from reports.importer import import_report
from reports.models import TestSession
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role, schema2


class TelemetryTests(PlatformTestCase):
    def test_private_analytics_requires_permission_for_html_and_json(self):
        for name in ["analytics", "yolo_analytics", "device_analytics", "telemetry_data"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        role(self.user, "Tester")
        self.assertEqual(self.client.get(reverse("analytics")).status_code, 403)
        role(self.user, "Developer")
        for name in ["analytics", "yolo_analytics", "device_analytics", "telemetry_data"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_analytics_permission_does_not_implicitly_grant_all_private_reports(self):
        import_report(json_file(schema2()), self.other)
        self.user.user_permissions.add(Permission.objects.get(codename="view_analytics"))
        response = self.client.get(reverse("analytics"))
        self.assertEqual(response.context["stats"]["sessions"], 0)

    def test_weighted_fps_uses_matching_frames_and_active_detection_time(self):
        import_report(json_file(schema2("a", frames=100, active_detection_ms=1000)), self.user)
        import_report(json_file(schema2("b", frames=100, active_detection_ms=9000)), self.user)
        import_report(json_file({"schema": 1, "app": {}, "device": {}}), self.user)
        stats = statistics(TestSession.objects.all())
        self.assertEqual(stats["fps"], 20)
        self.assertEqual(stats["fps_sessions"], 2)
        self.assertEqual(stats["frames"], 200)
        self.assertEqual(stats["devices"], 1)

    def test_mean_requires_sum_and_count_and_is_sample_weighted(self):
        data = schema2("a")
        data["metrics"]["yolo_inference_ms"] = {"n": 2, "sum": 20, "p50": 9, "p95": 11}
        import_report(json_file(data), self.user)
        data = schema2("b")
        data["metrics"]["yolo_inference_ms"] = {"n": 8, "sum": 160, "p50": 18, "p95": 22}
        import_report(json_file(data), self.user)
        data = schema2("c")
        data["metrics"]["yolo_inference_ms"] = {"n": 120, "p50": 100, "p95": 200}
        import_report(json_file(data), self.user)
        row = metric_aggregates(TestSession.objects.all())[0]
        self.assertEqual(row["mean"], 18)
        self.assertEqual(row["samples"], 130)
        self.assertEqual(row["measured_n"], 10)
        self.assertNotIn("p95", row)

    def test_real_schema1_preserves_missing_metrics_and_session_percentiles(self):
        report = import_report(json_file(), self.user)
        stats = statistics(TestSession.objects.all())
        self.assertIsNone(stats["fps"])
        self.assertIsNone(stats["frames"])
        self.assertIsNone(stats["detections"])
        self.assertEqual(stats["devices"], 0)
        self.assertTrue(all(row["mean"] is None for row in metric_aggregates(TestSession.objects.all())))
        role(self.user, "Developer")
        response = self.client.get(reverse("yolo_analytics"))
        self.assertContains(response, str(report.session_id))
        self.assertContains(response, "Нет данных")
        self.assertContains(response, "p95")

    def test_different_schemas_and_experiment_types_are_separate(self):
        import_report(json_file(), self.user)
        import_report(json_file(schema2("telemetry")), self.user)
        import_report(json_file(schema2("controlled", test_type="controlled")), self.user)
        role(self.user, "Developer")
        response = self.client.get(reverse("analytics"))
        self.assertEqual(response.context["stats"]["sessions"], 2)
        schemas = {r["session__schema_version"] for r in response.context["metric_aggregates"]}
        self.assertEqual(schemas, {1, 2})
        response = self.client.get(reverse("analytics"), {"test_type": "controlled"})
        self.assertEqual(response.context["stats"]["sessions"], 1)

    def test_filters_apply_to_html_and_authorized_chart_data(self):
        import_report(json_file(schema2("a")), self.user)
        data = schema2("b")
        data["device"]["model"] = "Other Phone"
        data["app"]["version_name"] = "test-2"
        data["statuses"]["mode"] = "connected"
        import_report(json_file(data), self.user)
        role(self.user, "Developer")
        for params in [{"device": "Test Phone"}, {"app": "test-1"}, {"mode": "offline"}, {"q": "a"},
                       {"start": "2026-11-24", "end": "2026-11-24", "app": "test-1"}]:
            response = self.client.get(reverse("analytics"), params, HTTP_HX_REQUEST="true")
            self.assertEqual(response.context["stats"]["sessions"], 1, params)
            self.assertNotContains(response, "<!doctype")
            self.assertIn("HX-Request", response["Vary"])
        response = self.client.get(reverse("telemetry_data"), {"device": "Test Phone"})
        versions = next(c for c in response.json()["charts"] if c["key"] == "versions")
        self.assertEqual(versions["rows"], [{"label": "test-1", "value": 1}])
        self.assertEqual(self.client.get(reverse("analytics"), {"start": "2030-01-01"}).context["stats"]["sessions"], 0)

    def test_invalid_filters_show_errors_instead_of_crashing_or_broadening_access(self):
        role(self.user, "Developer")
        for params in [{"start": "bad"}, {"sort": "password"}, {"mode": "invalid"}]:
            response = self.client.get(reverse("analytics"), params)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            self.assertEqual(response.context["stats"]["sessions"], 0)
            self.assertEqual(self.client.get(reverse("telemetry_data"), params).status_code, 400)

    def test_device_groups_include_versions_and_do_not_claim_unique_devices(self):
        import_report(json_file(schema2("a")), self.user)
        data = schema2("b")
        data["app"]["version_name"] = "test-2"
        import_report(json_file(data), self.user)
        rows = device_rows(TestSession.objects.all())
        self.assertEqual(len(rows), 2)
        self.assertEqual(statistics(TestSession.objects.all())["devices"], 1)
        self.assertEqual(rows[0]["fps"], 20)

    def test_multi_device_comparison_sort_and_measured_latency(self):
        for index, model in enumerate(["First Phone", "Second Phone", "Excluded Phone"]):
            data = schema2(str(index), frames=(index + 1) * 100)
            data["device"]["model"] = model
            data["metrics"]["ram_mb"] = {"n": 2, "sum": 400}
            data["metrics"]["yolo_to_confirmation_ms"] = {"n": 2, "sum": 100}
            import_report(json_file(data), self.user)
        role(self.user, "Developer")
        response = self.client.get(reverse("device_analytics"), {"compare_devices": "First Phone,Second Phone", "device_sort": "fps"})
        self.assertEqual(response.context["stats"]["devices"], 2)
        rows = response.context["device_rows"]
        self.assertEqual(rows[0]["device_model"], "Second Phone")
        self.assertEqual(rows[0]["ram_mb"], 200)
        self.assertEqual(rows[0]["yolo_to_confirmation_ms"], 50)

    def test_charts_are_from_aggregate_counts_not_fake_filler(self):
        self.assertTrue(all(not c["rows"] for c in charts(TestSession.objects.none())))
        import_report(json_file(schema2()), self.user)
        data = charts(TestSession.objects.all())
        classes = next(c for c in data if c["key"] == "classes")
        self.assertEqual(sum(r["value"] for r in classes["rows"]), 140)
        priorities = next(c for c in data if c["key"] == "priorities")
        self.assertEqual(sum(r["value"] for r in priorities["rows"]), 5)

    def test_session_search_sort_pagination_and_unknown_date(self):
        report = import_report(json_file(), self.user)
        for index in range(22):
            import_report(json_file(schema2(str(index), frames=index)), self.user)
        response = self.client.get(reverse("reports:index"), {"sort": "-frames"})
        self.assertEqual(response.context["page_obj"].paginator.count, 23)
        self.assertEqual(len(response.context["page_obj"]), 20)
        response = self.client.get(reverse("reports:index"), {"page": "2"}, HTTP_HX_REQUEST="true")
        self.assertNotContains(response, "<!doctype")
        self.assertEqual(len(response.context["page_obj"]), 3)
        response = self.client.get(reverse("reports:index"), {"q": str(report.session_id)})
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertEqual(self.client.get(reverse("reports:index"), {"start": "2026-11-24"}).context["page_obj"].paginator.count, 22)

    def test_analytics_sql_does_not_read_raw_report_payloads(self):
        import_report(json_file(), self.user)
        with self.assertNumQueries(1) as captured:
            statistics(TestSession.objects.all())
        self.assertNotIn('"payload"', captured.captured_queries[0]["sql"])
