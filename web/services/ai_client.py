"""HTTP adapter for the EXISTING mobile FastAPI contracts. No ML dependencies."""
import io
import json
import math
import re
from datetime import datetime, timezone

import httpx
from django.conf import settings
from PIL import Image


class AIError(Exception):
    """Safe message suitable for displaying and persisting."""


def number(value, minimum=0, maximum=1e12):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("Invalid numeric value")
    return value


def dimensions(data):
    values = (number(data["image_width"], 1, 8192), number(data["image_height"], 1, 8192))
    if any(int(value) != value for value in values):
        raise ValueError("Image dimensions must be whole pixels")
    return tuple(int(value) for value in values)


class AIClient:
    def __init__(self, transport=None):
        self.transport = transport

    def _request(self, method, path, **kwargs):
        try:
            with httpx.Client(base_url=settings.AI_BASE_URL + "/", transport=self.transport,
                              timeout=httpx.Timeout(settings.AI_TIMEOUT_SECONDS, connect=5),
                              trust_env=False, follow_redirects=False) as client:
                with client.stream(method, path.lstrip("/"), **kwargs) as response:
                    if response.status_code == 429:
                        raise AIError("AI-сервер занят. Повторите запрос позже.")
                    if response.status_code == 504:
                        raise AIError("Истекло время ожидания AI-сервера.")
                    if response.status_code != 200:
                        raise AIError(f"AI-сервер отклонил запрос (HTTP {response.status_code}).")
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 2 * 1024 * 1024:
                            raise AIError("AI-сервер вернул слишком большой ответ.")
                    result = json.loads(raw)
                    if not isinstance(result, dict):
                        raise ValueError("Expected JSON object")
                    return result
        except httpx.TimeoutException as exc:
            raise AIError("Истекло время ожидания AI-сервера.") from exc
        except httpx.HTTPError as exc:
            raise AIError("AI-сервер недоступен. Проверьте FastAPI и AI_BASE_URL.") from exc
        except (ValueError, UnicodeError) as exc:
            raise AIError("AI-сервер вернул некорректный JSON.") from exc

    def health(self):
        data = self._request("GET", "/health")
        if data.get("status") != "ok":
            raise AIError("AI-сервер не готов.")
        return {"status": "ok", "model": str(data.get("model", "не указана")), "device": str(data.get("device", "не указано"))}

    def detect(self, image_bytes, mime):
        data = self._request("POST", "/detect", files={"file": ("image.jpg" if mime == "image/jpeg" else "image.png", image_bytes, mime)})
        try:
            width, height = dimensions(data)
            timing = number(data.get("processing_ms", data.get("inference_ms")))
            items = data["detections"]
            if not isinstance(items, list) or len(items) > 1000:
                raise ValueError("Invalid detections")
            detections = []
            for item in items:
                name = item["class_name"]
                if not isinstance(name, str) or not 1 <= len(name) <= 120:
                    raise ValueError("Invalid class name")
                confidence = number(item["confidence"], 0, 1)
                box = item["bbox"]
                if not isinstance(box, list) or len(box) != 4:
                    raise ValueError("Invalid bounding box")
                x1, y1, x2, y2 = [number(v) for v in box]
                if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                    raise ValueError("Bounding box outside the image")
                detections.append(dict(class_name=name, confidence=confidence, x1=x1, y1=y1, x2=x2, y2=y2))
            return dict(width=width, height=height, processing_ms=timing, detections=detections,
                        model=str(data.get("model", ""))[:255])
        except (KeyError, TypeError, ValueError) as exc:
            raise AIError("Некорректный ответ YOLO: проверьте размеры, confidence и bbox xyxy.") from exc

    def describe(self, image_bytes, question, request_id):
        with Image.open(io.BytesIO(image_bytes)) as image:
            image = image.convert("RGB")
            image.thumbnail((768, 768))
            output = io.BytesIO()
            image.save(output, "JPEG", quality=85)
        if output.tell() > 768 * 1024:
            raise AIError("Не удалось подготовить JPEG в пределах лимита VLM 768 КБ.")
        data = self._request("POST", "/vlm/describe",
                             files={"image": ("scene.jpg", output.getvalue(), "image/jpeg")},
                             data={"question": question, "request_id": str(request_id),
                                   "captured_at": datetime.now(timezone.utc).isoformat()})
        try:
            description = data["description"]
            if (data["status"] != "success" or data["request_id"] != str(request_id)
                    or data["model"] != "qwen3-vl:2b-instruct" or not isinstance(description, str)
                    or not 1 <= len(description.strip()) <= 600 or not re.search("[а-яА-ЯёЁ]", description)):
                raise ValueError("Invalid VLM result")
            width, height = dimensions(data)
            return dict(description=description.strip(), processing_ms=number(data["processing_ms"]),
                        model=data["model"], width=width, height=height)
        except (KeyError, TypeError, ValueError) as exc:
            raise AIError("Некорректный ответ Qwen3-VL: ожидается русское описание и метаданные запроса.") from exc
