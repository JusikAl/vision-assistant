import io
import tempfile
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from analyses.models import Analysis, UploadedImage


def upload(name="scene.png", size=(200, 100), fmt="PNG", mime="image/png"):
    buffer = io.BytesIO()
    Image.new("RGB", size, "#5279ec").save(buffer, fmt)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=mime)


YOLO_RESPONSE = {"detections": [{"class_name": "person", "confidence": .91, "bbox": [10, 5, 100, 90]}],
                 "image_width": 200, "image_height": 100, "inference_ms": 12, "processing_ms": 17,
                 "depth_enabled": False, "safety_alerts": []}
YOLO_RESULT = {"detections": [{"class_name": "person", "confidence": .91, "x1": 10, "y1": 5, "x2": 100, "y2": 90}],
               "width": 200, "height": 100, "processing_ms": 17, "model": ""}
VLM_RESULT = {"description": "На снимке человек рядом с дверью.", "processing_ms": 1020,
              "width": 200, "height": 100, "model": "qwen3-vl:2b-instruct"}


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PlatformTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = tempfile.TemporaryDirectory()
        cls.media_override = override_settings(MEDIA_ROOT=cls.media.name)
        cls.media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.media_override.disable()
        cls.media.cleanup()

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user = User.objects.create_user(username="student", email="student@example.test", password="Strong-Research-2026")
        cls.other = User.objects.create_user(username="other", email="other@example.test", password="Strong-Research-2026")
        cls.admin = User.objects.create_superuser(username="admin", email="admin@example.test", password="Strong-Research-2026")

    def setUp(self):
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")

    def image(self, owner=None, title="Тестовая сцена"):
        return UploadedImage.objects.create(user=owner or self.user, image=upload(), filename="scene.png",
                                            title=title, width=200, height=100, file_size=100)

    def analysis(self, owner=None, **kwargs):
        owner = owner or self.user
        image = self.image(owner)
        return Analysis.objects.create(user=owner, image=image, model_type="yolo", status="success", processing_ms=17,
                                        image_width=200, image_height=100, **kwargs)
