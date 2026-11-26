import copy
import json
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse
from core.models import AuditLog
from reports.importer import import_report, parse_report
from reports.models import ClassCount, SessionMetric, TestReport, TestSession
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, mobile_report, role, schema2


class ReportImportTests(PlatformTestCase):
    def test_real_export_is_compatible_and_does_not_invent_missing_values(self):
        report = import_report(json_file(), self.user)
        session = report.session
        self.assertEqual(session.schema_version, 1)
        self.assertEqual(session.app_version, "0.1.0-beta.1")
        self.assertEqual(session.android_version, "36")
        self.assertEqual(session.mode, "offline")
        self.assertEqual(session.commands, 8)
        self.assertEqual(session.error_count, 2)
        for field in ["frames", "detections", "duration_ms", "active_detection_ms", "tested_at", "fps", "inference_sum_ms"]:
            self.assertIsNone(getattr(session, field), field)
        self.assertEqual(session.device_model, "")
        self.assertTrue(SessionMetric.objects.filter(session=session, name="yolo_inference_ms").exists())
        self.assertTrue(AuditLog.objects.filter(action="report.import").exists())

    def test_minimal_schema1_optional_fields_and_zero_are_distinct_from_absence(self):
        report = import_report(json_file({"schema": 1, "app": {}, "device": {}, "counters": {"commands_recognized": 0}}), self.user)
        self.assertEqual(report.session.commands, 0)
        self.assertIsNone(report.session.error_count)
        self.assertEqual(report.session.metrics, {})

    def test_rejects_corrupt_unicode_duplicate_keys_and_nonfinite_json(self):
        for raw in [b"{", b"\xff", b'{"schema":1,"schema":2}', b'{"schema":NaN}', b'{"schema": Infinity}', b"[1,2]", b"[" * 1500 + b"]" * 1500]:
            with self.subTest(raw=raw[:20]), self.assertRaises(ValidationError):
                parse_report(json_file(raw=raw))
        self.assertFalse(TestReport.objects.exists())

    def test_rejects_missing_required_fields_and_unsupported_versions(self):
        for data in [{}, {"schema": 3, "app": {}, "device": {}}, {"schema": True, "app": {}, "device": {}},
                     {"schema": 1, "app": {}}, {"schema": 1, "device": {}}, {"schema": 1, "app": [], "device": {}}]:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                parse_report(json_file(data))

    def test_validates_numeric_types_ranges_summaries_and_enums(self):
        base = {"schema": 1, "app": {}, "device": {}}
        cases = [{"metrics": {"yolo_inference_ms": {"n": True}}}, {"metrics": {"yolo_inference_ms": {"n": -1}}},
                 {"metrics": {"yolo_inference_ms": {"n": 2, "p50": 10, "p95": 5}}}, {"metrics": {"confidence": {"n": 1, "p50": 1.1}}},
                 {"counters": {"commands_recognized": "12"}}, {"device": {"android_sdk": -2}},
                 {"app": {"offline_only": "false"}}, {"metrics": {"yolo_inference_ms": {"p95": 1}}},
                 {"statuses": {"yolo": []}}, {"last_command": "secret transcript"},
                 {"errors": [{"component": "yolo", "code": "arbitrary raw exception"}]},
                 {"voice_trials": [{"phrase": "secret transcript"}]}]
        for patch_data in cases:
            with self.subTest(patch=patch_data), self.assertRaises(ValidationError):
                parse_report(json_file({**base, **patch_data}))

    @override_settings(REPORT_MAX_BYTES=128)
    def test_upload_size_is_bounded(self):
        with self.assertRaises(ValidationError):
            parse_report(json_file(raw=b" " * 129))

    def test_privacy_allowlist_applies_at_every_stored_level(self):
        data = mobile_report()
        secret = "PRIVATE-EXTRA-PAYLOAD"
        data.update(imei=secret, location=secret, audio=secret, camera_frames=[secret], transcript=secret)
        data["device"].update(serial=secret, medical=secret)
        data["app"]["token"] = secret
        data["metrics"]["yolo_inference_ms"]["raw_frames"] = secret
        data["errors"][0]["message"] = secret
        data["voice_trials"][0]["transcript"] = secret
        report = import_report(json_file(data), self.user)
        self.assertNotIn(secret, json.dumps(report.payload))
        self.assertNotIn("signing_certificate_sha256", report.payload["app"])
        self.assertNotIn(secret, json.dumps(report.session.metrics))

    def test_canonical_duplicate_does_not_change_statistics_or_expose_foreign_id(self):
        report = import_report(json_file(), self.other)
        data = mobile_report()
        data["untrusted_extra"] = "removed before hash"
        with self.assertRaises(ValidationError) as error:
            import_report(json_file(data), self.user)
        self.assertNotIn(str(report.pk), str(error.exception))
        self.assertEqual(TestSession.objects.count(), 1)
        self.assertEqual(TestReport.objects.count(), 1)

    def test_schema2_identity_deduplicates_modified_payload(self):
        import_report(json_file(schema2()), self.user)
        with self.assertRaises(ValidationError):
            import_report(json_file(schema2(frames=101)), self.user)
        self.assertEqual(TestSession.objects.count(), 1)

    def test_same_session_with_different_report_id_does_not_double_count(self):
        import_report(json_file(schema2(report_id="snapshot-a")), self.user)
        with self.assertRaises(ValidationError):
            import_report(json_file(schema2(report_id="snapshot-b")), self.user)

    def test_schema2_normalizes_aggregate_metrics_and_fps(self):
        report = import_report(json_file(schema2()), self.user)
        session = report.session
        self.assertEqual(session.fps, 20)
        self.assertEqual(session.inference_sum_ms, 100)
        self.assertEqual(session.inference_n, 10)
        self.assertEqual(session.tested_at.isoformat(), "2026-11-24T10:00:00+05:00")
        self.assertEqual(ClassCount.objects.filter(session=session).count(), 2)

    def test_schema2_rejects_invalid_times_ids_and_counters(self):
        for changes in [{"frames": -1}, {"frames": True}, {"active_detection_ms": 0}, {"active_detection_ms": 20000},
                        {"tested_at": "2026-11-24T10:00:00"}, {"tested_at": "invalid"},
                        {"test_type": "arbitrary"}, {"priority_counts": {"P7": 2}}, {"id": "<script>"}]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                parse_report(json_file(schema2(**changes)))

    def test_units_are_normalized_and_unknown_units_rejected(self):
        for unit, total in [("s", 0.1), ("us", 100000), ("ms", 100)]:
            data = schema2("units-" + unit)
            data["metrics"] = {"yolo_inference_ms": {"n": 10, "sum": total, "unit": unit}}
            report = import_report(json_file(data), self.user)
            self.assertEqual(report.session.inference_sum_ms, 100)
        data = schema2()
        data["metrics"]["yolo_inference_ms"]["unit"] = "minutes"
        with self.assertRaises(ValidationError):
            parse_report(json_file(data))

    def test_database_rejects_negative_timings(self):
        session = import_report(json_file(schema2()), self.user).session
        with self.assertRaises(IntegrityError), transaction.atomic():
            TestSession.objects.filter(pk=session.pk).update(duration_ms=-1)

    def test_report_creation_and_audit_are_atomic(self):
        for target in ["reports.importer.TestReport.objects.create", "reports.importer.audit"]:
            with self.subTest(target=target), patch(target, side_effect=RuntimeError("disk or DB failure")):
                with self.assertRaises(RuntimeError):
                    import_report(json_file(), self.user)
                self.assertFalse(TestSession.objects.exists())
                self.assertFalse(TestReport.objects.exists())
                self.assertFalse(SessionMetric.objects.exists())

    def test_database_uniqueness_protects_aggregate_rows(self):
        report = import_report(json_file(schema2()), self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClassCount.objects.create(session=report.session, name="person", count=1)


class ReportAccessTests(PlatformTestCase):
    def setUp(self):
        super().setUp()
        self.report = import_report(json_file(), self.other)

    def test_user_cannot_import_or_read_foreign_reports(self):
        self.assertEqual(self.client.get(reverse("reports:import")).status_code, 403)
        for name in ["reports:detail", "reports:download", "reports:delete"]:
            self.assertEqual(self.client.get(reverse(name, args=[self.report.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("test_session_detail", args=[self.report.session_id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("reports:index")).context["page_obj"].paginator.count, 0)

    def test_tester_imports_and_reads_only_own_report_and_can_delete_it(self):
        role(self.user, "Tester")
        response = self.client.post(reverse("reports:import"), {"report": json_file(schema2()), "consent": "on"})
        report = TestReport.objects.get(session__owner=self.user)
        self.assertRedirects(response, reverse("reports:detail", args=[report.pk]))
        self.assertEqual(self.client.get(reverse("reports:detail", args=[report.pk]))["Cache-Control"], "private, no-store")
        response = self.client.get(reverse("reports:download", args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(self.client.get(reverse("reports:detail", args=[self.report.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("reports:delete", args=[report.pk])).status_code, 302)
        self.assertFalse(TestSession.objects.filter(pk=report.session_id).exists())
        self.assertTrue(TestReport.objects.filter(pk=self.report.pk).exists())

    def test_developer_reads_authorized_reports_but_cannot_delete_foreign_reports(self):
        role(self.user, "Developer")
        self.assertEqual(self.client.get(reverse("reports:detail", args=[self.report.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse("reports:delete", args=[self.report.pk])).status_code, 404)

    def test_import_requires_consent_and_htmx_has_html_fallback(self):
        role(self.user, "Tester")
        response = self.client.post(reverse("reports:import"), {"report": json_file(schema2())})
        self.assertContains(response, "Обязательное поле")
        self.assertEqual(TestReport.objects.count(), 1)
        response = self.client.post(reverse("reports:import"), {"report": json_file(schema2()), "consent": "on"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Отчёт импортирован")
        self.assertNotContains(response, "<!doctype")

    @patch("reports.views.import_report", side_effect=DatabaseError("unavailable"))
    def test_save_failure_has_accessible_error(self, mocked):
        role(self.user, "Tester")
        response = self.client.post(reverse("reports:import"), {"report": json_file(schema2()), "consent": "on"})
        self.assertContains(response, "Не удалось сохранить отчёт")
        self.assertEqual(TestReport.objects.count(), 1)

    def test_csrf_required_for_htmx_upload_and_delete(self):
        role(self.user, "Tester")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(client.post(reverse("reports:import"), {"report": json_file(schema2()), "consent": "on"}, HTTP_HX_REQUEST="true").status_code, 403)

    def test_guest_cannot_download_private_json_and_no_public_media_route(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("reports:download", args=[self.report.pk])).status_code, 302)
        self.assertEqual(self.client.get("/media/private/report.json").status_code, 404)
