from unittest.mock import patch
from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse
from analyses.models import Analysis, Detection, VLMResult
from analytics.queries import analytics_data
from core.models import AuditLog
from experiments.models import Experiment
from services.ai_client import AIError
from .helpers import PlatformTestCase, YOLO_RESULT, VLM_RESULT


class IntegrationTests(PlatformTestCase):
    @patch("services.analysis.AIClient")
    def test_both_models_htmx_storage_experiment_repeat_and_render(self, MockClient):
        MockClient.return_value.detect.return_value = YOLO_RESULT
        MockClient.return_value.describe.return_value = VLM_RESULT
        image = self.image()
        experiment = Experiment.objects.create(owner=self.user, title="Research", model_type="vlm", question="Что видно?")
        response = self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "both", "question": "Опиши сцену", "experiment": experiment.pk}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "На снимке человек рядом с дверью.")
        self.assertContains(response, "viewBox=\"0 0 200 100\"")
        self.assertContains(response, "person")
        self.assertNotContains(response, "<!doctype")
        self.assertEqual(Analysis.objects.filter(status="success").count(), 2)
        self.assertEqual(Detection.objects.count(), 1)
        self.assertEqual(VLMResult.objects.count(), 1)
        self.assertEqual(experiment.analyses.get().model_type, "vlm")
        vlm = Analysis.objects.get(model_type="vlm")
        self.assertEqual(self.client.post(reverse("analysis_repeat", args=[vlm.pk])).status_code, 302)
        self.assertEqual(Analysis.objects.count(), 3)
        for name in ["dashboard", "demo", "history", "experiments", "image_analytics", "profile", "password_change"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name, obj in [("image_detail", image), ("analysis_detail", vlm), ("experiment_detail", experiment), ("experiment_edit", experiment)]:
            self.assertEqual(self.client.get(reverse(name, args=[obj.pk])).status_code, 200, name)

    @patch("services.analysis.AIClient")
    def test_failure_is_saved_and_other_model_can_succeed(self, MockClient):
        MockClient.return_value.detect.side_effect = AIError("AI-сервер недоступен.")
        MockClient.return_value.describe.return_value = VLM_RESULT
        self.client.post(reverse("analyze", args=[self.image().pk]), {"model_type": "both"})
        self.assertEqual(Analysis.objects.get(model_type="yolo").status, "failed")
        self.assertEqual(Analysis.objects.get(model_type="vlm").status, "success")
        self.assertFalse(Detection.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action="ai.failed").count(), 1)

    @override_settings(AI_REQUESTS_PER_MINUTE=1)
    @patch("services.analysis.AIClient")
    def test_rate_limit_reservation_cannot_be_bypassed_by_deleting_result(self, MockClient):
        MockClient.return_value.detect.return_value = YOLO_RESULT
        image = self.image()
        self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "yolo"})
        Analysis.objects.all().delete()
        response = self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "yolo"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Лимит AI-запросов")
        self.assertFalse(Analysis.objects.exists())
        self.assertEqual(MockClient.return_value.detect.call_count, 1)

    def test_forged_experiment_and_invalid_model(self):
        image = self.image()
        experiment = Experiment.objects.create(owner=self.other, title="Other", model_type="yolo")
        self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "yolo", "experiment": experiment.pk})
        self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "arbitrary"})
        self.assertFalse(Analysis.objects.exists())

    def test_analytics_uses_real_owned_database_rows(self):
        own = self.analysis()
        foreign = self.analysis(self.other)
        Detection.objects.create(analysis=own, **YOLO_RESULT["detections"][0])
        foreign.model_type = "vlm"
        foreign.processing_ms = 99999
        foreign.save()
        data = analytics_data(self.user)
        self.assertEqual(data["stats"]["total"], 1)
        self.assertEqual(data["stats"]["avg_ms"], 17)
        self.assertEqual(data["stats"]["vlm"], 0)
        self.assertEqual(data["classes"][0]["count"], 1)
        self.assertEqual(sum(day["count"] for day in data["daily"]), 1)
        self.assertEqual(analytics_data(self.admin)["stats"]["total"], 2)
        experiment = Experiment.objects.create(owner=self.user, title="Compare", model_type="yolo")
        experiment.analyses.add(own)
        comparison = analytics_data(self.user)["comparison"][0]
        self.assertEqual((comparison.result_count, comparison.success_count, comparison.failed_count, comparison.avg_ms), (1, 1, 0, 17))

    def test_history_filters_date_status_pagination_and_htmx(self):
        first = self.analysis()
        image = first.image
        Analysis.objects.bulk_create([Analysis(user=self.user, image=image, model_type="vlm", status="failed") for _ in range(14)])
        response = self.client.get(reverse("history"))
        self.assertEqual(len(response.context["page_obj"]), 12)
        response = self.client.get(reverse("history"), {"model": "yolo", "status": "success"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertNotContains(response, "<!doctype")
        self.assertEqual(self.client.get(reverse("history"), {"date": "not-a-date"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("history"), {"date": "2000-01-01"}).context["page_obj"].paginator.count, 0)

    def test_admin_permissions_and_private_publication(self):
        analysis = self.analysis(self.other, is_public=True, notes="PRIVATE NOTE")
        self.assertEqual(self.client.get(reverse("operations")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.client.logout()
        response = self.client.get(reverse("public_result", args=[analysis.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "PRIVATE NOTE")
        self.assertNotContains(response, str(analysis.image_id))
        self.assertEqual(self.client.get(reverse("image_file", args=[analysis.image_id])).status_code, 302)
        analysis.is_public = False
        analysis.save()
        self.assertEqual(self.client.get(reverse("public_result", args=[analysis.pk])).status_code, 404)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        for name in ["operations", "admin:index", "admin:accounts_user_changelist", "admin:core_auditlog_changelist"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        response = self.client.get(reverse("image_file", args=[analysis.image_id]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(b"".join(response.streaming_content))

    def test_group_admin_cannot_grant_superuser_or_edit_superusers(self):
        self.user.is_staff = True
        self.user.save()
        self.user.groups.add(Group.objects.get(name="Admin"))
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("operations")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:accounts_user_change", args=[self.admin.pk])).status_code, 302)
        response = self.client.get(reverse("admin:accounts_user_change", args=[self.other.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="is_superuser"')
        self.assertNotContains(response, 'name="user_permissions"')

    @patch("dashboard.views.AIClient")
    def test_health_unavailable_does_not_break_dashboard(self, MockClient):
        MockClient.return_value.health.side_effect = AIError("AI-сервер недоступен.")
        self.assertContains(self.client.get(reverse("service_status")), "недоступен")
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_admin_object_pages_and_private_preview(self):
        analysis = self.analysis()
        Detection.objects.create(analysis=analysis, **YOLO_RESULT["detections"][0])
        experiment = Experiment.objects.create(owner=self.user, title="Admin test", model_type="yolo")
        experiment.analyses.add(analysis)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        for name, obj in [("admin:analyses_uploadedimage_change", analysis.image),
                          ("admin:analyses_analysis_change", analysis),
                          ("admin:experiments_experiment_change", experiment),
                          ("admin:accounts_user_change", self.user)]:
            response = self.client.get(reverse(name, args=[obj.pk]))
            self.assertEqual(response.status_code, 200, name)
            self.assertNotContains(response, analysis.image.image.name)
