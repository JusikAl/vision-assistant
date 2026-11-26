from django.db import connection
from django.test.utils import CaptureQueriesContext
from analytics.engine import component_charts, event_counts, metric_rows, ratio, session_summaries, trial_commands, value_state
from analytics.registry import METRICS
from reports.importer import COUNTERS, METRICS as IMPORT_METRICS, import_report
from reports.models import TestSession
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, schema2


class ExtendedEngineTests(PlatformTestCase):
    def test_all_four_real_mobile_exports_still_import_and_deduplicate(self):
        from django.conf import settings
        from django.core.exceptions import ValidationError
        from reports.models import TestReport
        for name in ["tz11_initial_voice_report.json", "tz11_live_voice_code4.json", "tz11_live_voice_code5.json", "tz11_bare_wake_code8.json"]:
            raw = (settings.BASE_DIR.parent / "docs" / name).read_bytes()
            imported = import_report(json_file(raw=raw), self.user)
            self.assertEqual(imported.session.schema_version, 1)
            self.assertNotIn("sum", next(iter(imported.session.metrics.values())))
            with self.assertRaises(ValidationError):
                import_report(json_file(raw=raw), self.user)
        self.assertEqual(TestReport.objects.count(), 4)

    def test_registry_supported_sources_are_exactly_existing_import_allowlist(self):
        self.assertEqual({m.source for m in METRICS.values() if m.aggregation == "weighted_mean"}, IMPORT_METRICS)
        self.assertEqual({m.source for m in METRICS.values() if m.aggregation == "counter"}, COUNTERS)
        self.assertTrue(all(not m.schemas for m in METRICS.values() if m.section in {"depth", "scene"}))

    def test_real_report_supports_voice_and_tts_without_inventing_other_data(self):
        import_report(json_file(), self.user)
        scope = TestSession.objects.all()
        rows = metric_rows(scope, "asr")
        recognized = next(r for r in rows if r["key"] == "commands_recognized" and r["schema"] == 1)
        self.assertEqual(recognized["value"], 8)
        share = next(r for r in rows if r["key"] == "asr_operational_share" and r["schema"] == 1)
        self.assertEqual(share["value"], 32)
        self.assertIn("не точность", share["limitation"])
        self.assertTrue(any(r["observed"] for r in metric_rows(scope, "tts")))
        self.assertTrue(all(r["value"] is None for r in metric_rows(scope, "depth")))
        self.assertTrue(all(r["state"] == "unsupported" for r in metric_rows(scope, "scene")))
        self.assertTrue(all(r["value"] is None for r in metric_rows(scope, "vlm")))

    def test_weighted_mean_partial_coverage_min_max_and_no_averaged_percentiles(self):
        for identity, summary in [("a", {"n": 2, "sum": 20, "p50": 9, "p95": 12, "min": 7, "max": 13}),
                                  ("b", {"n": 8, "sum": 160, "p50": 17, "p95": 22, "min": 12, "max": 25}),
                                  ("c", {"n": 120, "p50": 100, "p95": 200})]:
            data = schema2(identity)
            data["metrics"] = {"confirmation_to_tts_ms": summary}
            import_report(json_file(data), self.user)
        row = next(r for r in metric_rows(TestSession.objects.all(), "tts") if r["key"] == "confirmation_to_tts_ms" and r["schema"] == 2)
        self.assertEqual((row["value"], row["samples"], row["mean_samples"]), (18, 130, 10))
        self.assertEqual((row["minimum"], row["maximum"]), (7, 25))
        self.assertNotIn("p95", row)
        self.assertEqual(session_summaries(TestSession.objects.all(), "tts").count(), 3)

    def test_zero_missing_unsupported_insufficient_invalid_are_distinct(self):
        self.assertEqual(value_state(0, 10), "available")
        self.assertEqual(value_state(None, 0), "missing")
        self.assertEqual(value_state(None, 0, supported=False), "unsupported")
        self.assertEqual(value_state(0, 1), "insufficient")
        self.assertEqual(value_state(float("nan"), 10), "invalid")
        self.assertEqual(value_state(-1, 10), "invalid")

    def test_counters_do_not_mix_schemas_and_absence_is_not_zero(self):
        import_report(json_file({"schema": 1, "app": {}, "device": {}, "counters": {"tts_cancelled": 0}}), self.user)
        data = schema2()
        data["counters"] = {"tts_cancelled": 4}
        import_report(json_file(data), self.user)
        rows = metric_rows(TestSession.objects.all(), "tts")
        self.assertEqual([r["value"] for r in rows if r["key"] == "tts_cancelled"], [0, 4])
        self.assertTrue(all(r["value"] is None for r in rows if r["key"] == "tts_interrupted"))

    def test_paired_denominator_excludes_missing_counter_and_checks_zero(self):
        for identity, counters in [("a", {"commands_recognized": 8, "commands_unknown": 2}),
                                   ("b", {"commands_recognized": 1000}), ("c", {"commands_unknown": 999})]:
            data = schema2(identity)
            data["counters"] = counters
            import_report(json_file(data), self.user)
        row = next(r for r in metric_rows(TestSession.objects.all(), "asr") if r["key"] == "asr_operational_share" and r["schema"] == 2)
        self.assertEqual((row["value"], row["samples"], row["report_count"]), (80, 10, 1))
        for a, b in [(1, 0), (None, 10), (11, 10), (-1, 10)]:
            self.assertIsNone(ratio(a, b))

    def test_error_and_command_histograms_use_only_sanitized_enum_windows(self):
        import_report(json_file(), self.user)
        errors = event_counts(TestSession.objects.all(), "asr")
        self.assertEqual(sum(row["value"] for row in errors), 2)
        self.assertTrue(all(row["schema"] == 1 for row in errors))
        trials = trial_commands(TestSession.objects.all())
        self.assertGreater(sum(row["value"] for row in trials), 0)
        self.assertTrue(any("ручных" in c["title"] for c in component_charts(TestSession.objects.all(), "asr")))

    def test_safety_uses_priority_counts_not_yolo_class_counts(self):
        import_report(json_file(schema2()), self.user)
        charts = component_charts(TestSession.objects.all(), "safety")
        priority = next(c for c in charts if c["key"] == "safety-priorities")
        self.assertEqual(sum(r["value"] for r in priority["rows"]), 5)
        self.assertFalse(any("person" in r["label"] for c in charts for r in c["rows"]))

    def test_empty_depth_and_scene_do_not_generate_filler_charts(self):
        self.assertEqual(component_charts(TestSession.objects.none(), "depth"), [])
        self.assertEqual(component_charts(TestSession.objects.none(), "scene"), [])

    def test_main_aggregation_does_not_transfer_raw_payload(self):
        import_report(json_file(), self.user)
        with CaptureQueriesContext(connection) as captured:
            metric_rows(TestSession.objects.all(), "tts")
        self.assertLessEqual(len(captured), 2)
        self.assertFalse(any('"payload"' in q["sql"] for q in captured))
