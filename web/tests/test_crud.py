from pathlib import Path
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from analyses.models import Analysis, Detection, UploadedImage
from core.models import AuditLog
from experiments.models import Experiment, ExperimentAnalysis
from .helpers import PlatformTestCase, YOLO_RESULT, upload


class CRUDTests(PlatformTestCase):
    def test_image_upload_read_edit_delete_and_file_cleanup(self):
        response = self.client.post(reverse("demo"), {"title": "Снимок кампуса", "image": upload("../../unsafe.png")})
        image = UploadedImage.objects.get()
        self.assertRedirects(response, reverse("image_detail", args=[image.pk]))
        self.assertTrue(image.image.name.startswith(f"private/{self.user.pk}/"))
        self.assertNotIn("unsafe", image.image.name)
        self.assertEqual((image.width, image.height), (200, 100))
        response = self.client.get(reverse("image_file", args=[image.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))
        self.assertEqual(self.client.post(reverse("image_edit", args=[image.pk]), {"title": "Новое имя"}).status_code, 302)
        image.refresh_from_db()
        self.assertEqual(image.title, "Новое имя")
        path = Path(image.image.path)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("image_delete", args=[image.pk]))
        self.assertFalse(path.exists())
        self.assertFalse(UploadedImage.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="image.delete").exists())

    def test_reject_fake_mime_corrupt_and_oversized_uploads(self):
        for image in [upload(mime="text/html"), upload(fmt="JPEG", mime="image/png"),
                      SimpleUploadedFile("fake.png", b"<script>alert(1)</script>", content_type="image/png"),
                      SimpleUploadedFile("large.png", b"x" * (10 * 1024 * 1024 + 1), content_type="image/png"),
                      upload(size=(8193, 1))]:
            with self.subTest(name=image.name, size=image.size):
                response = self.client.post(reverse("demo"), {"title": "Bad", "image": image})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(UploadedImage.objects.exists())

    def test_normalization_strips_appended_content(self):
        image = upload()
        image.file.seek(0, 2)
        image.file.write(b"SECRET-APPENDED-PAYLOAD")
        image.size = image.file.tell()
        image.seek(0)
        self.client.post(reverse("demo"), {"title": "Normalized", "image": image})
        stored = UploadedImage.objects.get()
        self.assertNotIn(b"SECRET-APPENDED-PAYLOAD", stored.image.read())

    def test_owner_permissions_for_every_object_route(self):
        analysis = self.analysis(self.other)
        experiment = Experiment.objects.create(owner=self.other, title="Private", model_type="yolo")
        image = analysis.image
        for name, obj in [("image_detail", image), ("image_file", image), ("image_edit", image), ("image_delete", image),
                          ("analysis_detail", analysis), ("analysis_edit", analysis), ("analysis_delete", analysis),
                          ("experiment_detail", experiment), ("experiment_edit", experiment), ("experiment_delete", experiment)]:
            for method in [self.client.get, self.client.post]:
                self.assertEqual(method(reverse(name, args=[obj.pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("analyze", args=[image.pk]), {"model_type": "yolo"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("analysis_repeat", args=[analysis.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("history")), "Тестовая сцена")

    def test_experiment_full_crud_membership_and_delete_preserves_results(self):
        analysis = self.analysis()
        data = {"title": "Кампус", "description": "Сравнение сцен", "model_type": "yolo", "question": "Опиши снимок", "status": "draft", "analyses": [analysis.pk]}
        response = self.client.post(reverse("experiment_create"), data)
        experiment = Experiment.objects.get()
        self.assertRedirects(response, reverse("experiment_detail", args=[experiment.pk]))
        self.assertEqual(list(experiment.analyses.all()), [analysis])
        data.update(title="Коридор", status="completed")
        self.assertEqual(self.client.post(reverse("experiment_edit", args=[experiment.pk]), data).status_code, 302)
        experiment.refresh_from_db()
        self.assertEqual(experiment.title, "Коридор")
        self.assertContains(self.client.get(reverse("experiments")), "Коридор")
        self.client.post(reverse("experiment_delete", args=[experiment.pk]))
        self.assertTrue(Analysis.objects.filter(pk=analysis.pk).exists())
        self.assertFalse(ExperimentAnalysis.objects.exists())

    def test_cannot_attach_another_owners_or_different_models_result(self):
        foreign = self.analysis(self.other)
        data = {"title": "Forbidden", "description": "", "model_type": "yolo", "question": "Вопрос", "status": "draft", "analyses": [foreign.pk]}
        self.assertEqual(self.client.post(reverse("experiment_create"), data).status_code, 200)
        self.assertFalse(Experiment.objects.exists())
        own = self.analysis()
        data.update(model_type="vlm", analyses=[own.pk])
        self.assertEqual(self.client.post(reverse("experiment_create"), data).status_code, 200)
        self.assertFalse(Experiment.objects.exists())

    def test_results_edit_escape_and_delete(self):
        analysis = self.analysis()
        self.client.post(reverse("analysis_edit", args=[analysis.pk]), {"notes": "<script>alert(1)</script>", "user": self.other.pk, "is_public": "on", "status": "failed"})
        analysis.refresh_from_db()
        self.assertEqual(analysis.user_id, self.user.pk)
        self.assertFalse(analysis.is_public)
        self.assertEqual(analysis.status, "success")
        self.assertContains(self.client.get(reverse("analysis_detail", args=[analysis.pk])), "&lt;script&gt;")
        self.client.post(reverse("analysis_delete", args=[analysis.pk]))
        self.assertTrue(UploadedImage.objects.filter(pk=analysis.image_id).exists())
        self.assertFalse(Analysis.objects.exists())

    def test_database_constraints_and_cascades(self):
        analysis = self.analysis()
        Detection.objects.create(analysis=analysis, **YOLO_RESULT["detections"][0])
        experiment = Experiment.objects.create(owner=self.user, title="Cascade", model_type="yolo")
        ExperimentAnalysis.objects.create(experiment=experiment, analysis=analysis)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExperimentAnalysis.objects.create(experiment=experiment, analysis=analysis)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Detection.objects.create(analysis=analysis, class_name="bad", confidence=1.2, x1=0, y1=0, x2=10, y2=10)
        analysis.image.delete()
        self.assertFalse(Analysis.objects.exists())
        self.assertFalse(Detection.objects.exists())
        self.assertFalse(ExperimentAnalysis.objects.exists())
        self.assertTrue(Experiment.objects.exists())

    def test_read_only_gets_do_not_delete(self):
        image = self.image()
        self.assertEqual(self.client.get(reverse("image_delete", args=[image.pk])).status_code, 200)
        self.assertTrue(UploadedImage.objects.filter(pk=image.pk).exists())
        self.assertEqual(self.client.get(reverse("analyze", args=[image.pk])).status_code, 405)
