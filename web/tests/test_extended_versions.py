from django.core.exceptions import ValidationError
from django.http import QueryDict
from analytics.extended import comparison_data
from analytics.versions import available_versions, compare, relative_change
from reports.importer import import_report
from reports.models import TestSession
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, mobile_report, schema2


class VersionComparisonTests(PlatformTestCase):
    def build(self, identity, build, total=100, n=10, **conditions):
        data = schema2(identity, **conditions)
        data["app"] = {"version_name": "same-name", "version_code": build}
        data["metrics"] = {"yolo_inference_ms": {"n": n, "sum": total}}
        return import_report(json_file(data), self.user)

    def result(self):
        scope = TestSession.objects.all()
        versions = sorted(available_versions(scope), key=lambda row: int(row["build"] or 0))
        return compare(scope, versions, versions[0]["key"])

    def latency(self, rows):
        return [r for r in rows if r["metric"] == "yolo_inference_ms"]

    def test_build_codes_distinguish_same_version_name_and_weighted_change(self):
        self.build("a", 1, 20, 2)
        self.build("b", 1, 180, 8)
        self.build("c", 2, 300, 20)
        versions = available_versions(TestSession.objects.all())
        self.assertEqual({v["key"] for v in versions}, {"same-name#1", "same-name#2"})
        row = self.latency(self.result())[0]
        self.assertEqual((row["base_value"], row["candidate_value"]), (20, 15))
        self.assertEqual((row["absolute_change"], row["relative_change"]), (-5, -25))
        self.assertTrue(row["comparable"])
        self.assertIn("выше", row["change"])
        self.assertTrue(any("выборок различаются" in warning for warning in row["warnings"]))

    def test_different_device_model_mode_android_and_schema_never_merge(self):
        self.build("a", 1)
        for identity, changes in [("device", {}), ("model", {"model_version": "other-model"}), ("mode", {})]:
            report = self.build(identity, 2, **changes)
            if identity == "device":
                TestSession.objects.filter(pk=report.session_id).update(device_model="Other")
            elif identity == "mode":
                TestSession.objects.filter(pk=report.session_id).update(mode="connected")
        self.assertTrue(all(not row["comparable"] for row in self.latency(self.result())))
        self.assertTrue(all(row["absolute_change"] is None for row in self.latency(self.result())))

    def test_unknown_conditions_and_small_samples_have_no_improvement_claim(self):
        self.build("a", 1, n=2, total=20)
        self.build("b", 2, n=4, total=20)
        rows = self.latency(self.result())
        self.assertFalse(rows[0]["comparable"])
        self.assertIn("Недостаточная", " ".join(rows[0]["warnings"]))
        TestSession.objects.update(model_version="")
        self.assertTrue(all(not row["comparable"] for row in self.latency(self.result())))

    def test_zero_baseline_has_absolute_but_no_relative_change(self):
        self.build("a", 1, total=0)
        self.build("b", 2, total=20)
        row = self.latency(self.result())[0]
        self.assertEqual(row["absolute_change"], 2)
        self.assertIsNone(row["relative_change"])
        self.assertIn("ниже", row["change"])
        for baseline in [None, 0, float("nan"), float("inf")]:
            self.assertIsNone(relative_change(baseline, 1))

    def test_percentile_only_means_are_missing_not_reconstructed(self):
        self.build("a", 1)
        data = schema2("b")
        data["app"] = {"version_name": "same-name", "version_code": 2}
        data["metrics"] = {"yolo_inference_ms": {"n": 100, "p50": 5, "p95": 9}}
        import_report(json_file(data), self.user)
        row = self.latency(self.result())[0]
        self.assertIsNone(row["candidate_value"])
        self.assertFalse(row["comparable"])

    def test_snapshot_schema1_builds_show_values_without_claiming_comparability(self):
        for build in [1, 2]:
            data = mobile_report()
            data["app"]["version_code"] = build
            data["metrics"] = {"yolo_inference_ms": {"n": 10, "sum": 100}}
            import_report(json_file(data), self.user)
        self.assertTrue(all(not row["comparable"] for row in self.result()))

    def test_fps_uses_active_detection_time_and_counts_remain_neutral(self):
        self.build("a", 1, frames=100, duration_ms=100000, active_detection_ms=5000)
        self.build("b", 2, frames=150, duration_ms=100000, active_detection_ms=5000)
        rows = self.result()
        fps = next(row for row in rows if row["metric"] == "fps")
        self.assertEqual((fps["base_value"], fps["candidate_value"], fps["relative_change"]), (20, 30, 50))
        self.assertIn("выше", fps["change"])
        self.assertTrue(all(not row["comparable"] for row in rows if row["metric"] in {"sessions", "errors"}))

    def test_bounded_cohorts_and_version_selection_validation(self):
        self.build("a", 1)
        self.build("b", 2)
        choices = available_versions(TestSession.objects.all())
        initial = comparison_data(TestSession.objects.all(), QueryDict())
        self.assertEqual(initial["form"]["baseline"].value(), initial["versions"][0]["key"])
        submitted = QueryDict(mutable=True)
        submitted.setlist("versions", [row["key"] for row in reversed(initial["versions"])])
        submitted["baseline"] = initial["form"]["baseline"].value()
        reapplied = comparison_data(TestSession.objects.all(), submitted)
        self.assertEqual({r["baseline"] for r in initial["rows"]}, {r["baseline"] for r in reapplied["rows"]})
        with self.assertRaises(ValidationError):
            compare(TestSession.objects.all(), choices, choices[0]["key"], max_groups=0)
        for query in ["versions=private", "versions=same-name%231", "versions=same-name%231&versions=same-name%232&baseline=private"]:
            data = comparison_data(TestSession.objects.all(), QueryDict(query))
            self.assertFalse(data["form"].is_valid())
            self.assertEqual(data["rows"], [])
