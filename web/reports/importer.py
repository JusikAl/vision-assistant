"""Strict, versioned allowlist adapters for mobile exports. Never persist input bytes."""
import hashlib
import json
import math
import re
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from core.models import audit
from .models import ClassCount, PriorityCount, SessionMetric, TestReport, TestSession

METRICS = {
    "oww_inference_ms", "oww_score_peak", "microphone_rms", "vosk_load_ms", "vosk_audio_ms",
    "vosk_after_speech_ms", "vosk_compute_ms", "tts_native_start_ms", "confirmation_to_tts_ms",
    "camera_to_tts_ms", "camera_to_yolo_ms", "yolo_inference_ms", "yolo_to_confirmation_ms",
    "command_to_tts_ms", "preprocessing_ms", "postprocessing_ms", "total_processing_ms",
    "safety_confirmation_ms", "vlm_response_ms", "ram_mb", "confidence",
}
COUNTERS = {
    "wake_activations", "commands_recognized", "commands_unknown", "no_command", "voice_errors",
    "wake_errors", "vosk_primary_unknown", "vosk_alternatives_conflict", "vosk_rejected_describe",
    "vosk_rejected_describe_environment", "critical_alerts", "warnings", "cancelled_warnings",
    "cooldown_skips", "stale_detections", "tts_cancelled", "tts_interrupted",
}
COMPONENTS = {"oww", "vosk", "yolo", "tts", "mode"}
STATES = {"uninitialized", "loading", "ready", "listening", "processing", "speaking", "idle", "handoff",
          "cancelled", "error", "disposed", "commandExecution", "loadingModel", "offline", "connected", "stopped", "unavailable"}
ERROR_CODES = {"init_failed", "audio_failed", "recognition_failed", "timeout", "share_failed", "no_command", "inference_failed"}
COMMANDS = {"unknown", "start", "stop", "describe", "describeEnvironment", "repeat", "help", "enableWarnings", "disableWarnings"}


def invalid(field):
    raise ValidationError(f"Некорректное поле отчёта: {field}.")


def obj(value, field):
    if not isinstance(value, dict):
        invalid(field)
    return value


def number(value, field, *, integer=False, maximum=10**12):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= maximum or not math.isfinite(value):
        invalid(field)
    if integer and not isinstance(value, int):
        invalid(field)
    return value


def token(value, field, size=120):
    if not isinstance(value, str) or not re.fullmatch(r"[\w .:+/()\-]{1,%d}" % size, value, re.ASCII):
        invalid(field)
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def pairs_unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            invalid("повторяющийся JSON-ключ")
        data[key] = value
    return data


def parse_report(upload):
    limit = getattr(settings, "REPORT_MAX_BYTES", 2 * 1024 * 1024)
    if upload.size > limit:
        raise ValidationError("Размер JSON-отчёта не должен превышать 2 МБ.")
    raw = upload.read(limit + 1)
    if len(raw) > limit:
        invalid("размер файла")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs_unique,
                          parse_constant=lambda _: invalid("нечисловое значение"))
    except (ValueError, UnicodeError, RecursionError):
        raise ValidationError("Не удалось прочитать JSON. Нужен корректный UTF-8 JSON-отчёт.") from None
    data = obj(data, "report")
    schema = data.get("schema")
    if type(schema) is not int or schema not in {1, 2}:
        invalid("schema: поддерживаются версии 1 и 2")
    app = obj(data.get("app"), "app")
    device = obj(data.get("device"), "device")
    clean = {"schema": schema, "app": {}, "device": {}}
    for key in ("version_name", "application_id"):
        if key in app:
            clean["app"][key] = token(app[key], f"app.{key}", 64)
    for key in ("version_code",):
        if key in app:
            clean["app"][key] = number(app[key], key, integer=True, maximum=2**31-1)
    for key in ("offline_only", "oww_enabled", "oww_actions_enabled"):
        if key in app:
            if type(app[key]) is not bool:
                invalid(key)
            clean["app"][key] = app[key]
    if "oww_threshold" in app:
        clean["app"]["oww_threshold"] = number(app["oww_threshold"], "oww_threshold", maximum=1)
    if "android_sdk" in device:
        clean["device"]["android_sdk"] = number(device["android_sdk"], "android_sdk", integer=True, maximum=1000)
    if "model" in device:
        clean["device"]["model"] = token(device["model"], "device.model")
    if "abis" in device:
        abis = device["abis"]
        if not isinstance(abis, list) or len(abis) > 4 or any(a not in ["arm64-v8a", "armeabi-v7a", "x86", "x86_64"] for a in abis):
            invalid("device.abis")
        clean["device"]["abis"] = abis
    statuses = obj(data.get("statuses", {}), "statuses")
    clean["statuses"] = {}
    for k in COMPONENTS & statuses.keys():
        if not isinstance(statuses[k], str) or statuses[k] not in STATES:
            invalid(f"statuses.{k}")
        clean["statuses"][k] = statuses[k]
    counters = obj(data.get("counters", {}), "counters")
    clean["counters"] = {k: number(v, k, integer=True) for k, v in counters.items() if k in COUNTERS}
    metrics = obj(data.get("metrics", {}), "metrics")
    clean["metrics"] = {}
    for key, value in metrics.items():
        if key not in METRICS:
            continue
        value = obj(value, key)
        if "n" not in value:
            invalid(f"{key}.n")
        summary = {"n": number(value["n"], f"{key}.n", integer=True, maximum=10**9)}
        for stat in ("last", "p50", "p95", "p99", "sum", "min", "max"):
            if stat in value:
                summary[stat] = number(value[stat], f"{key}.{stat}", maximum=1 if key in {"confidence", "oww_score_peak"} and stat != "sum" else 10**12)
        unit = value.get("unit", "ms" if key.endswith("_ms") else "mb" if key == "ram_mb" else "rms" if key == "microphone_rms" else "ratio")
        expected_unit = "ms" if key.endswith("_ms") else "mb" if key == "ram_mb" else "rms" if key == "microphone_rms" else "ratio"
        if not isinstance(unit, str) or (unit != expected_unit and not (expected_unit == "ms" and unit in {"s", "us"})):
            invalid(f"{key}.unit")
        factor = 1000 if unit == "s" else 0.001 if unit == "us" else 1
        if factor != 1:
            for stat in set(summary) - {"n"}:
                summary[stat] = number(summary[stat] * factor, f"{key}.{stat}")
        if summary["n"] == 0 and any(v != 0 for k, v in summary.items() if k != "n"):
            invalid(key)
        if "p50" in summary and "p95" in summary and summary["p50"] > summary["p95"]:
            invalid(f"{key}: p50 > p95")
        clean["metrics"][key] = summary
    if "errors" in data:
        errors = data["errors"]
        if not isinstance(errors, list) or len(errors) > 10000:
            invalid("errors")
        clean["errors"] = []
        for row in errors:
            row = obj(row, "errors[]")
            if not isinstance(row.get("component"), str) or row["component"] not in COMPONENTS or not isinstance(row.get("code"), str) or row["code"] not in ERROR_CODES:
                invalid("errors[]")
            item = {"component": row["component"], "code": row["code"]}
            if "elapsed_ms" in row:
                item["elapsed_ms"] = number(row["elapsed_ms"], "elapsed_ms")
            clean["errors"].append(item)
    if "last_command" in data:
        if not isinstance(data["last_command"], str) or data["last_command"] not in COMMANDS:
            invalid("last_command")
        clean["last_command"] = data["last_command"]
    # Trial fields are enum/numeric only. Unknown text and extra keys are dropped.
    if "voice_trials" in data:
        trials = data["voice_trials"]
        if not isinstance(trials, list) or len(trials) > 1000:
            invalid("voice_trials")
        clean["voice_trials"] = []
        enums = {"expected_command": COMMANDS, "recognized_command": COMMANDS,
                 "condition": {"quiet", "conversation", "outdoor_safe", "near", "far", "fast", "slow", "unseen_speaker"},
                 "phrase": {"hey_navi", "hey_nadya", "hey_navigator", "hey_nami", "ordinary"},
                 "oww_result": {"hit", "miss", "false_activation", "correct_rejection", "interrupted"},
                 "vosk_result": {"not_applicable", "correct", "interrupted", "incorrect_or_missing"},
                 "interrupted_by": {"safety_warning", "background", "navigation"}}
        for trial in trials:
            trial = obj(trial, "voice_trials[]")
            item = {}
            for key, choices in enums.items():
                if key in trial:
                    if not isinstance(trial[key], str) or trial[key] not in choices:
                        invalid(f"voice_trials.{key}")
                    item[key] = trial[key]
            for key in ("expected_wake", "activated"):
                if key in trial:
                    if type(trial[key]) is not bool:
                        invalid(key)
                    item[key] = trial[key]
            for key in ("activation_count", "attempt_to_activation_ms", "command_to_tts_ms"):
                if key in trial:
                    item[key] = number(trial[key], key, integer=key == "activation_count")
            clean["voice_trials"].append(item)
    fields = dict(schema_version=schema, app_version=clean["app"].get("version_name", ""),
                  android_version=str(clean["device"].get("android_sdk", "")), device_model=clean["device"].get("model", ""),
                  metrics=clean["metrics"], counters=clean["counters"],
                  commands=clean["counters"].get("commands_recognized"), critical_alerts=clean["counters"].get("critical_alerts"),
                  error_count=len(clean["errors"]) if "errors" in clean else None)
    mode = clean["statuses"].get("mode")
    fields["mode"] = mode if mode in {"offline", "connected"} else ("offline" if app.get("offline_only") is True else "")
    # Schema 2 is an explicit optional web adapter, not a claim that Flutter exports it today.
    if schema == 2:
        session = obj(data.get("session"), "session")
        clean["session"] = {}
        for key in ("id", "report_id", "model_version"):
            if key in session:
                clean["session"][key] = token(session[key], f"session.{key}")
        if "tested_at" in session:
            if not isinstance(session["tested_at"], str):
                invalid("tested_at")
            try:
                date = parse_datetime(session["tested_at"])
            except ValueError:
                date = None
            if not date or timezone.is_naive(date):
                invalid("tested_at: требуется часовой пояс")
            fields["tested_at"] = date
            clean["session"]["tested_at"] = date.isoformat()
        for key in ("duration_ms", "active_detection_ms", "frames", "detections"):
            if key in session:
                value = number(session[key], key, integer=key in {"frames", "detections"})
                fields[key] = clean["session"][key] = value
        if fields.get("frames", 0) > 0 and fields.get("active_detection_ms") == 0:
            invalid("active_detection_ms")
        if fields.get("duration_ms") is not None and fields.get("active_detection_ms", 0) > fields["duration_ms"]:
            invalid("active_detection_ms > duration_ms")
        test_type = session.get("test_type", "telemetry")
        if not isinstance(test_type, str) or test_type not in {"telemetry", "controlled"}:
            invalid("test_type")
        fields["test_type"] = clean["session"]["test_type"] = test_type
        fields["source_id"] = clean["session"].get("id", "")
        fields["model_version"] = clean["session"].get("model_version", "")
        for key in ("class_counts", "priority_counts"):
            counts = obj(session.get(key, {}), key)
            if len(counts) > 500:
                invalid(key)
            # Class identifiers only; free text is not accepted here.
            normalized = {}
            for k, v in counts.items():
                if not re.fullmatch(r"[a-zA-Z0-9_ -]{1,64}", k):
                    invalid(key)
                if key == "priority_counts" and k not in {"P0", "P1", "P2", "P3"}:
                    invalid(key)
                normalized[k] = number(v, key, integer=True)
            fields[key] = clean["session"][key] = normalized
    inference = fields["metrics"].get("yolo_inference_ms", {})
    if "sum" in inference and inference["n"]:
        fields.update(inference_sum_ms=inference["sum"], inference_n=inference["n"])
    digest = hashlib.sha256(canonical(clean)).hexdigest()
    # Schema 1 lacks an ID; content identifies a snapshot. Schema 2 IDs prevent changed duplicates.
    session_id = clean.get("session", {}).get("id")
    identity = {"id": session_id} if session_id else {"report_id": clean.get("session", {}).get("report_id")}
    fields["identity_hash"] = hashlib.sha256(canonical({"schema": schema, **identity})).hexdigest() if any(identity.values()) else digest
    return clean, fields, digest


def import_report(upload, user):
    clean, fields, digest = parse_report(upload)
    try:
        with transaction.atomic():
            session = TestSession.objects.create(owner=user, **fields)
            report = TestReport.objects.create(session=session, content_hash=digest, payload=clean)
            SessionMetric.objects.bulk_create([
                SessionMetric(session=session, name=name, n=summary["n"], total=summary.get("sum"),
                              p50=summary.get("p50"), p95=summary.get("p95"), p99=summary.get("p99"))
                for name, summary in fields["metrics"].items()])
            ClassCount.objects.bulk_create([ClassCount(session=session, name=k, count=v) for k, v in session.class_counts.items()])
            PriorityCount.objects.bulk_create([PriorityCount(session=session, name=k, count=v) for k, v in session.priority_counts.items()])
            audit(user, "report.import", report)
    except IntegrityError:
        # Do not expose the ID or owner of a duplicate imported by somebody else.
        if TestReport.objects.filter(content_hash=digest).exists() or TestSession.objects.filter(identity_hash=fields["identity_hash"]).exists():
            raise ValidationError("Этот отчёт или снимок сессии уже импортирован. Статистика не изменена.") from None
        raise
    return report
