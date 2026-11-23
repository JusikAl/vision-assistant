import copy
from email import policy
from email.parser import BytesParser
import io

import httpx
from django.test import SimpleTestCase, override_settings
from PIL import Image
from services.ai_client import AIClient, AIError
from .helpers import YOLO_RESPONSE, upload


@override_settings(AI_BASE_URL="http://ai.test:8000", AI_TIMEOUT_SECONDS=2)
class AIClientTests(SimpleTestCase):
    def make_client(self, payload, status=200):
        return AIClient(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=payload)))

    def test_detect_contract_and_normalized_results(self):
        def handler(request):
            self.assertEqual(request.url.path, "/detect")
            self.assertIn(b'name="file"', request.content)
            self.assertNotIn(b'name="image"', request.content)
            return httpx.Response(200, json=YOLO_RESPONSE)
        result = AIClient(httpx.MockTransport(handler)).detect(upload().read(), "image/png")
        self.assertEqual(result["detections"][0]["x2"], 100)
        self.assertEqual(result["processing_ms"], 17)
        self.assertEqual(result["model"], "")

    def test_vlm_contract_jpeg_resize_and_russian_response(self):
        def handler(request):
            self.assertEqual(request.url.path, "/vlm/describe")
            multipart = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content)
            parts = {p.get_param("name", header="content-disposition"): p for p in multipart.iter_parts()}
            self.assertEqual(parts["request_id"].get_content().strip(), "test-request")
            self.assertIn("+00:00", parts["captured_at"].get_content())
            self.assertEqual(parts["image"].get_content_type(), "image/jpeg")
            jpeg = parts["image"].get_payload(decode=True)
            self.assertLessEqual(len(jpeg), 768 * 1024)
            with Image.open(io.BytesIO(jpeg)) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertLessEqual(max(image.size), 768)
            return httpx.Response(200, json={"request_id": "test-request", "status": "success",
                "description": "На снимке человек рядом с дверью.", "model": "qwen3-vl:2b-instruct", "processing_ms": 100,
                "image_width": 768, "image_height": 384})
        result = AIClient(httpx.MockTransport(handler)).describe(upload(size=(2000, 1000)).read(), "Опиши сцену", "test-request")
        self.assertIn("человек", result["description"])

    def test_reject_malformed_yolo_responses(self):
        for change in [lambda d: d.update(image_width=0), lambda d: d.update(image_height=50.5), lambda d: d.update(detections=None),
                       lambda d: d["detections"][0].update(confidence=float("nan")),
                       lambda d: d["detections"][0].update(confidence=True),
                       lambda d: d["detections"][0].update(bbox=[100, 1, 20, 10]),
                       lambda d: d["detections"][0].update(bbox=[1, 1, 201, 99])]:
            data = copy.deepcopy(YOLO_RESPONSE)
            change(data)
            with self.assertRaises(AIError):
                self.make_client(data).detect(b"test", "image/png")

    def test_reject_vlm_bad_status_id_model_description(self):
        base = {"request_id": "a", "status": "success", "description": "На снимке дверь.", "model": "qwen3-vl:2b-instruct", "image_width": 200, "image_height": 100, "processing_ms": 1}
        for update in [{"request_id": "wrong"}, {"description": "English only"}, {"description": "я" * 601}, {"model": "other"}, {"status": "error"}]:
            with self.subTest(update=update), self.assertRaises(AIError):
                self.make_client({**base, **update}).describe(upload().read(), "Опиши", "a")

    def test_errors_status_timeout_connection_invalid_json(self):
        for status in [400, 429, 500, 503, 504]:
            with self.subTest(status=status), self.assertRaises(AIError):
                self.make_client({"detail": "private internal exception"}, status).detect(b"test", "image/png")
        for exc in [httpx.ReadTimeout("timeout"), httpx.ConnectError("connection")]:
            def handler(request):
                raise exc
            with self.assertRaises(AIError):
                AIClient(httpx.MockTransport(handler)).detect(b"test", "image/png")
        for content in [b"invalid json", b"[]", b"x" * (2 * 1024 * 1024 + 1)]:
            client = AIClient(httpx.MockTransport(lambda request: httpx.Response(200, content=content)))
            with self.assertRaises(AIError):
                client.detect(b"test", "image/png")

    def test_health(self):
        self.assertEqual(self.make_client({"status": "ok", "model": "best.pt", "device": "cpu"}).health()["status"], "ok")
        with self.assertRaises(AIError):
            self.make_client({"status": "loading"}).health()
