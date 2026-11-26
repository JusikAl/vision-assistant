import copy
import json
from pathlib import Path
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mobile_schema1.json"


def mobile_report():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def json_file(data=None, raw=None):
    return SimpleUploadedFile("report.json", raw if raw is not None else json.dumps(data if data is not None else mobile_report()).encode(), content_type="application/json")


def schema2(identity="test-session-1", **changes):
    data = {"schema": 2, "app": {"version_name": "test-1"}, "device": {"model": "Test Phone", "android_sdk": 36},
            "statuses": {"mode": "offline"}, "metrics": {"yolo_inference_ms": {"n": 10, "sum": 100, "p50": 9, "p95": 14}},
            "errors": [], "session": {"id": identity, "tested_at": "2026-11-24T10:00:00+05:00", "duration_ms": 10000,
                "active_detection_ms": 5000, "frames": 100, "detections": 140, "model_version": "test-yolo-1", "test_type": "telemetry",
                "class_counts": {"person": 100, "chair": 40}, "priority_counts": {"P0": 2, "P1": 3}}}
    data["session"].update(changes)
    return copy.deepcopy(data)


def role(user, name):
    user.groups.add(Group.objects.get(name=name))
    for key in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
        user.__dict__.pop(key, None)
