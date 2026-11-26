import csv
import io
import json
from unittest.mock import patch
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from analytics.exporting import CSV_COLUMNS, csv_cell, export_bundle, serialize
from analytics.forms import EXPORT_SECTIONS
from django.http import QueryDict
from reports.importer import import_report
from reports.models import TestSession
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role, schema2


class AnalyticsExportTests(PlatformTestCase):
    def test_device_samples_and_csv_comparison_caveats_are_preserved(self):
        data = schema2("device-n")
        data["metrics"]["ram_mb"] = {"n": 2, "sum": 400}
        import_report(json_file(data), self.user)
        device = self.download(section="devices").json()
        ram = next(row for row in device["rows"] if row["key"] == "ram_mb")
        self.assertEqual((ram["value"], ram["samples"], ram["state"]), (200, 2, "insufficient"))
        bundle = export_bundle(TestSession.objects.all(), "tts", QueryDict())
        bundle["rows"] = [{"key": "fps", "comparable": False, "change": "Нет сопоставимого изменения", "warnings": ["Неизвестные условия"]}]
        row = next(csv.DictReader(io.StringIO(serialize(bundle, "csv").decode("utf-8"))))
        self.assertEqual(row["comparable"], "False")
        self.assertIn("Неизвестные условия", row["warnings"])

    def test_database_timeout_is_friendly_and_does_not_leak_sql(self):
        from django.db import OperationalError
        with patch("analytics.exporting.export_bundle", side_effect=OperationalError("private SQL")):
            response = self.download()
        self.assertEqual(response.status_code, 503)
        self.assertIn("Сузьте фильтры", response.json()["error"])
        self.assertNotIn("private SQL", response.content.decode())
        self.assertEqual(self.download().status_code, 200)

    def setUp(self):
        super().setUp()
        role(self.user, "Developer")
        self.report = import_report(json_file(), self.user)
        import_report(json_file(schema2()), self.user)

    def download(self, **params):
        return self.client.get(reverse("analytics_export"), {"download": "1", "section": "tts", "format": "json", **params})

    def test_every_section_exports_valid_json_and_utf8_csv(self):
        for section, _ in EXPORT_SECTIONS:
            with self.subTest(section=section):
                response = self.download(section=section)
                self.assertEqual(response.status_code, 200)
                bundle = response.json()
                self.assertEqual(bundle["export_version"], 1)
                self.assertEqual(bundle["section"], section)
                self.assertIn("generated_at", bundle)
                self.assertIn("summary", bundle)
                self.assertNotIn("NaN", response.content.decode())
                self.assertIn("attachment;", response["Content-Disposition"])
                self.assertIn("no-store", response["Cache-Control"])
                response = self.download(section=section, format="csv")
                self.assertEqual(response.status_code, 200)
                rows = csv.reader(io.StringIO(response.content.decode("utf-8")))
                self.assertEqual(next(rows), list(CSV_COLUMNS))
                self.assertGreater(len(list(rows)), 0)

    def test_active_filters_and_schema_separation(self):
        bundle = self.download(schema="2", device="Test Phone").json()
        self.assertEqual(bundle["selected_snapshots"], 1)
        self.assertEqual(set(bundle["summary"]), {"2"})
        self.assertEqual(bundle["filters"]["device"], "Test Phone")
        self.assertFalse(any(row.get("schema") == 1 and row.get("value") is not None for row in bundle["rows"]))
        self.assertEqual(self.download(start="2026-11-24", end="2026-11-24").json()["selected_snapshots"], 1)

    def test_export_never_contains_owner_source_id_or_payload(self):
        for section in ["tts", "sessions", "overview", "devices"]:
            body = self.download(section=section).content.decode("utf-8")
            for private in [self.user.email, self.user.username, '"owner"', '"source_id"', '"payload"', '"application_id"', '"voice_trials"']:
                self.assertNotIn(private, body)

    def test_partial_visibility_excludes_other_users_and_versions(self):
        self.user.groups.clear()
        self.user.user_permissions.add(Permission.objects.get(codename="view_analytics"))
        hidden = schema2("private")
        hidden["device"]["model"] = "Confidential Phone"
        hidden["app"]["version_name"] = "Confidential Version"
        import_report(json_file(hidden), self.other)
        response = self.download(section="sessions")
        self.assertEqual(response.json()["selected_snapshots"], 2)
        self.assertNotIn("Confidential", response.content.decode())
        response = self.download(section="versions", versions=["Confidential Version", "test-1"])
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Confidential", response.content.decode())

    def test_invalid_parameters_rejected_before_aggregation(self):
        for params in [{"section": "unknown"}, {"format": "xml"}, {"schema": "88"}, {"start": "invalid"}, {"owner": self.other.pk}, {"raw": "1"}, {"mode": "invalid"}]:
            with patch("analytics.exporting.export_bundle") as aggregate:
                self.assertEqual(self.download(**params).status_code, 400, params)
                aggregate.assert_not_called()

    @override_settings(ANALYTICS_EXPORT_MAX_SESSIONS=1)
    def test_snapshot_limit_checked_before_heavy_aggregations(self):
        with patch("analytics.exporting.metric_rows") as aggregate:
            response = self.download()
            self.assertEqual(response.status_code, 400)
            aggregate.assert_not_called()
        self.assertEqual(self.download(schema="1").status_code, 200)

    def test_row_and_byte_limits(self):
        with override_settings(ANALYTICS_EXPORT_MAX_ROWS=1):
            self.assertEqual(self.download().status_code, 400)
        with override_settings(ANALYTICS_EXPORT_MAX_BYTES=32):
            for output_format in ["json", "csv"]:
                self.assertEqual(self.download(format=output_format).status_code, 400)

    def test_csv_formula_injection_and_quoting(self):
        for value in ["=2+2", "+cmd", "-cmd", "@SUM(A1)", "  =X", "\ttext", "\rtext", "\ntext"]:
            self.assertEqual(csv_cell(value), "'" + value)
        self.assertEqual(csv_cell(-5), -5)
        self.assertEqual(csv_cell(None), "")
        bundle = export_bundle(TestSession.objects.all(), "tts", QueryDict())
        bundle["rows"] = [{"label": '=HYPERLINK("https://invalid.test")', "value": 0}, {"label": 'Запятая, кавычка " и\nновая строка', "value": None}]
        rows = list(csv.DictReader(io.StringIO(serialize(bundle, "csv").decode("utf-8"))))
        self.assertTrue(rows[0]["label"].startswith("'="))
        self.assertEqual(rows[0]["value"], "0")
        self.assertEqual(rows[1]["value"], "")
        self.assertEqual(rows[1]["label"], bundle["rows"][1]["label"])

    def test_percentiles_are_per_session_and_mean_requires_sum(self):
        bundle = self.download().json()
        definitions = bundle["metric_definitions"]["confirmation_to_tts_ms"]
        self.assertEqual(definitions["required_source_fields"], ["metrics.confirmation_to_tts_ms.n", "metrics.confirmation_to_tts_ms.sum"])
        summaries = [r for r in bundle["rows"] if r.get("state") == "session_percentiles"]
        self.assertTrue(summaries)
        self.assertTrue(all(r["session_id"] for r in summaries))
        self.assertTrue(all("p95" not in row for row in bundle["rows"] if row.get("state") != "session_percentiles"))

    def test_distributions_export_sanitized_error_and_trial_aggregates(self):
        bundle = self.download(section="asr").json()
        keys = {row["key"] for row in bundle["rows"]}
        self.assertIn("asr_error_types", keys)
        self.assertIn("asr_trial_commands", keys)
        safety = self.download(section="safety").json()
        self.assertTrue(any(row["key"] == "safety_priorities" for row in safety["rows"]))
        self.assertFalse(any(row.get("label") == "person" for row in safety["rows"]))

    def test_version_export_uses_selected_builds_and_baseline(self):
        for build in [1, 2]:
            data = schema2("build-" + str(build))
            data["app"] = {"version_name": "V", "version_code": build}
            import_report(json_file(data), self.user)
        response = self.download(section="versions", versions=["V#1", "V#2"], baseline="V#2")
        self.assertEqual(response.status_code, 200)
        rows = response.json()["rows"]
        self.assertTrue(rows)
        self.assertTrue(all("сборка 2" in row["baseline"] for row in rows))

    def test_missing_sources_are_explicit_and_nan_cannot_serialize(self):
        bundle = self.download(section="depth").json()
        self.assertTrue(all(row["state"] == "unsupported" and row["value"] is None for row in bundle["rows"]))
        bundle["rows"] = [{"value": float("nan")}]
        with self.assertRaises(ValueError):
            serialize(bundle, "json")
