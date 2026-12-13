import asyncio
import base64
import io
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from vlm_router import create_vlm_router
from vlm_service import VlmNetworkAndBodyLimit, VlmService, VlmSettings


def jpeg(size=(64, 32), fmt="JPEG"):
    target = io.BytesIO()
    Image.new("RGB", size, "green").save(target, fmt)
    return target.getvalue()


def request_fields(request_id="test-1"):
    return {"request_id": request_id, "question": "Опиши окружение", "captured_at": datetime.now(timezone.utc).isoformat()}


def response(text="На снимке видны зелёная стена и окно."):
    return httpx.Response(200, json={"done": True, "done_reason": "stop", "message": {"content": text}, "load_duration": 2_000_000})


def run_check(check, handler=lambda request: response(), address="127.0.0.1", settings=None, evidence=None):
    async def run():
        service = VlmService(settings=settings, transport=httpx.MockTransport(handler), evidence=evidence)
        app = FastAPI()
        app.add_middleware(VlmNetworkAndBodyLimit, settings=service.settings)
        app.include_router(create_vlm_router(service))
        app.get("/health")(service.health)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(address, 1234)), base_url="http://test") as client:
            await check(client, service)
    asyncio.run(run())


def test_real_jpeg_reaches_chat_and_correlates_result():
    import json
    def handler(request):
        data = json.loads(request.content)
        assert request.url.path == "/api/chat" and data["stream"] is True
        assert data["model"] == "qwen3-vl:2b-instruct"
        image = Image.open(io.BytesIO(base64.b64decode(data["messages"][1]["images"][0])))
        assert image.size == (64, 32)
        return response()

    async def check(client, _):
        fields = request_fields()
        result = await client.post("/vlm/describe", data=fields, files={"image": ("frame.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 200
        assert result.json()["request_id"] == fields["request_id"]
        assert result.json()["timings"]["load_ms"] == 2
        assert result.json()["first_completed_request"] is True
        assert result.json()["model_http_ms"] >= 0
        fields = request_fields("test-warm")
        warm = await client.post("/vlm/describe", data=fields, files={"image": ("frame.jpg", jpeg(), "image/jpeg")})
        assert warm.json()["first_completed_request"] is False
    run_check(check, handler)


@pytest.mark.parametrize("data,content_type,status", [
    (b"", "image/jpeg", 400), (b"broken", "image/jpeg", 400),
    (jpeg(fmt="PNG"), "image/jpeg", 400), (jpeg(), "image/png", 400),
    (bytes(800_000), "image/jpeg", 413), (jpeg((3000, 2000)), "image/jpeg", 400),
])
def test_invalid_images_never_reach_ollama(data, content_type, status):
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("bad.jpg", data, content_type)})
        assert result.status_code == status
    def handler(_):
        pytest.fail("Invalid image reached Ollama")
    run_check(check, handler)


@pytest.mark.parametrize("text", ["", "English text only", "я" * 601, "Путь свободен и безопасен.", "Идите вперёд.", "Дверь в 5 метрах."])
def test_empty_overlong_or_navigation_advice_rejected(text):
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 503
    run_check(check, lambda request: response(text))


@pytest.mark.parametrize("kind,status", [("unavailable", 503), ("timeout", 504), ("missing_model", 503)])
def test_upstream_errors(kind, status):
    def handler(request):
        if kind == "unavailable":
            raise httpx.ConnectError("offline")
        if kind == "timeout":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(404, json={"error": "missing model"})
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == status
    run_check(check, handler)


def test_untrusted_network_denied():
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 403
    run_check(check, address="8.8.8.8")


def test_parallel_request_and_cancel_release_slot_for_reconnect():
    ready = asyncio.Event()
    gate = asyncio.Event()
    async def handler(request):
        ready.set()
        await gate.wait()
        return response()
    async def check(client, service):
        async def post(id):
            return await client.post("/vlm/describe", data=request_fields(id), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        first = asyncio.create_task(post("first"))
        await ready.wait()
        assert (await post("second")).status_code == 429
        assert (await client.delete("/vlm/requests/first")).json()["cancelled"] is True
        assert (await first).status_code == 499
        assert not service.jobs
        gate.set()
        assert (await post("third")).status_code == 200
    run_check(check, handler)


def test_question_with_detector_hint_reaches_the_model_verbatim():
    # The app appends confirmed YOLO objects to the describe question and keeps it within 500 characters.
    import json
    question = ("Опиши, что находится перед камерой. Детектор препятствий на телефоне видит: "
                "человек впереди (2), столб слева. Описание не должно противоречить этому списку; "
                "не добавляй объектов, которых не видно.")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["messages"][1]["content"])
        return response()

    async def check(client, _):
        fields = {**request_fields(), "question": question}
        assert (await client.post("/vlm/describe", data=fields, files={"image": ("f.jpg", jpeg(), "image/jpeg")})).status_code == 200
        fields = {**request_fields("too-long"), "question": "а" * 501}
        assert (await client.post("/vlm/describe", data=fields, files={"image": ("f.jpg", jpeg(), "image/jpeg")})).status_code == 422
    run_check(check, handler)
    assert seen == [question]


def test_only_one_image_and_timezone_required():
    async def check(client, _):
        fields = request_fields()
        fields["captured_at"] = "2026-11-20T12:00:00"
        assert (await client.post("/vlm/describe", data=fields, files={"image": ("f.jpg", jpeg(), "image/jpeg")})).status_code == 400
        assert (await client.post("/vlm/describe", data=request_fields(), files=[("image", ("1.jpg", jpeg(), "image/jpeg")), ("image", ("2.jpg", jpeg(), "image/jpeg"))])).status_code == 400
    run_check(check)


def test_loopback_and_fixed_model_required():
    with pytest.raises(ValueError):
        VlmSettings(ollama_url="https://ollama.com")
    with pytest.raises(ValueError):
        VlmSettings(model="qwen3-vl:235b-cloud")


def test_chunked_oversize_body_is_rejected_before_file_spooling():
    async def check(client, _):
        body = (b'--bound\r\nContent-Disposition: form-data; name="image"; filename="f.jpg"\r\n'
                b'Content-Type: image/jpeg\r\n\r\n' + bytes(900_000) + b'\r\n--bound--\r\n')
        async def chunks():
            for offset in range(0, len(body), 16384):
                yield body[offset:offset+16384]
        result = await client.post('/vlm/describe', content=chunks(),
                                   headers={'Content-Type': 'multipart/form-data; boundary=bound'})
        assert result.status_code == 413
    run_check(check)


@pytest.mark.parametrize("kind,available", [("ready", True), ("missing", False),
                                         ("offline", False), ("timeout", False), ("invalid", False)])
def test_health_checks_inventory_without_inference(kind, available):
    def handler(request):
        assert request.method == "GET" and request.url.path == "/api/tags"
        if kind == "offline":
            raise httpx.ConnectError("Ollama stopped")
        if kind == "timeout":
            raise httpx.ReadTimeout("Ollama hung")
        if kind == "invalid":
            return httpx.Response(200, json={"models": None})
        return httpx.Response(200, json={"models": [{"name": "qwen3-vl:2b-instruct" if kind == "ready" else "other:latest"}]})

    async def check(client, _):
        result = await client.get("/health")
        assert result.status_code == 200
        assert result.json() == {"status": "ok", "vlm_available": available, "model": "qwen3-vl:2b-instruct",
                                 "engine": "ollama"}
    run_check(check, handler)


def test_untrusted_health_denied():
    async def check(client, _):
        assert (await client.get("/health")).status_code == 403
    run_check(check, address="8.8.8.8")


def test_discovery_is_nonce_bound_private_signed_and_rate_limited(monkeypatch):
    import json
    import pairing
    from lan_discovery import DiscoveryProtocol
    class Transport:
        sent = []
        def sendto(self, data, address):
            self.sent.append((json.loads(data), address))
    pin = "ab" * 32
    monkeypatch.setenv("VLM_TLS_SHA256", pin)
    protocol = DiscoveryProtocol(VlmSettings(allowed_networks="192.168.10.3/24", pairing_code="ABCDEFGHJKLM"), 8123)
    transport = Transport()
    protocol.connection_made(transport)
    query = b"NAVI_VLM_DISCOVER " + b"a" * 32
    protocol.datagram_received(query, ("8.8.8.8", 1111))
    protocol.datagram_received(b"bad", ("192.168.10.5", 1111))
    assert not transport.sent
    protocol.datagram_received(query, ("192.168.10.5", 1111))
    protocol.datagram_received(query, ("192.168.10.5", 1111))
    auth = pairing.discovery_signature("ABCDEFGHJKLM", "a" * 32, 8123, pin)
    assert transport.sent == [({"service": "navi-vlm-v2", "port": 8123, "nonce": "a" * 32,
                                "tls_sha256": pin, "auth": auth}, ("192.168.10.5", 1111))]


def test_lan_clients_need_the_pairing_token():
    import pairing
    settings = VlmSettings(allowed_networks="127.0.0.0/8,192.168.10.0/24", pairing_code="ABCDEFGHJKLM")

    async def check(client, _):
        assert (await client.get("/health")).status_code == 401
        wrong = {"X-Navi-Token": pairing.auth_token("HJKLMNPQRSTU")}
        assert (await client.get("/health", headers=wrong)).status_code == 401
        right = {"X-Navi-Token": pairing.auth_token("ABCDEFGHJKLM")}
        assert (await client.get("/health", headers=right)).status_code == 200
    run_check(check, address="192.168.10.5", settings=settings)

    async def local(client, _):
        assert (await client.get("/health")).status_code == 200  # the website on this PC
    run_check(local, settings=settings)


def test_without_a_pairing_code_only_loopback_is_served():
    settings = VlmSettings(allowed_networks="127.0.0.0/8,192.168.10.0/24")

    async def check(client, _):
        assert (await client.get("/health", headers={"X-Navi-Token": "0" * 64})).status_code == 401
    run_check(check, address="192.168.10.5", settings=settings)


def test_pairing_codes_are_normalized_and_kept(tmp_path):
    import pairing
    assert pairing.normalize(" abcd-efgh-jklm ") == "ABCDEFGHJKLM"
    assert pairing.normalize("ABCD-EFGH-JKL0") is None  # 0 and O are not in the alphabet
    assert pairing.normalize("ABCD-EFGH") is None  # old 8-character codes
    assert pairing.display("ABCDEFGHJKLM") == "ABCD-EFGH-JKLM"
    assert pairing.normalize("") is None
    code = pairing.ensure_code(tmp_path)
    assert pairing.CODE.fullmatch(code)
    assert pairing.ensure_code(tmp_path) == code
    assert pairing.token_ok(code, pairing.auth_token(code).upper().encode())
    assert not pairing.token_ok(code, bytes([255]))
    with pytest.raises(ValueError):
        VlmSettings(pairing_code="abcdefgh")


@pytest.mark.parametrize("kind", ["success", "failure", "cancel"])
def test_vlm_lifecycle_joins_disconnect_watcher_and_inference(kind):
    ready = asyncio.Event()
    async def handler(request):
        if kind == "cancel":
            ready.set()
            await asyncio.Event().wait()
        if kind == "failure":
            return httpx.Response(503)
        return response()

    async def check(client, service):
        before = asyncio.all_tasks()
        async def post():
            return await client.post('/vlm/describe', data=request_fields(),
                                     files={'image': ('f.jpg', jpeg(), 'image/jpeg')})
        if kind == "cancel":
            job = asyncio.create_task(post())
            await ready.wait()
            assert (await client.delete('/vlm/requests/test-1')).json()['cancelled'] is True
            result = await job
        else:
            result = await post()
        assert result.status_code == {"success": 200, "failure": 503, "cancel": 499}[kind]
        assert not service.jobs
        assert not (asyncio.all_tasks() - before)
    run_check(check, handler)


def test_detect_body_is_capped_before_multipart_parsing():
    from fastapi import Request

    async def run():
        app = FastAPI()
        app.add_middleware(VlmNetworkAndBodyLimit, settings=VlmSettings(), extra_limits={"/detect": 1000})

        @app.post("/detect")
        async def detect(request: Request):
            return {"size": len(await request.body())}

        async def chunks():
            for _ in range(3):
                yield b"x" * 600

        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.post("/detect", content=b"x" * 2000)).status_code == 413
            assert (await client.post("/detect", content=chunks())).status_code == 413
            assert (await client.post("/detect", content=b"x" * 500)).json() == {"size": 500}
    asyncio.run(run())


def test_warm_up_loads_model_with_one_token_and_image():
    import json
    seen = []

    def handler(request):
        data = json.loads(request.content)
        seen.append(data)
        return httpx.Response(200, json={"done": True, "message": {"content": "Н"}, "load_duration": 27_000_000_000})

    service = VlmService(transport=httpx.MockTransport(handler))
    result = asyncio.run(service.warm_up())
    assert result["status"] == "ok" and result["load_ms"] == 27000
    (payload,) = seen
    # A number: Ollama rejects "-1" as a string ("missing unit in duration").
    assert payload["model"] == "qwen3-vl:2b-instruct" and payload["keep_alive"] == -1
    assert payload["options"]["num_predict"] == 1
    assert len(payload["messages"][1]["images"]) == 1
    assert not service._lock.locked() and service._completed_requests == 0


@pytest.mark.parametrize("failure", ["connect", "status", "json"])
def test_warm_up_never_raises(failure):
    def handler(request):
        if failure == "connect":
            raise httpx.ConnectError("Ollama is not running", request=request)
        if failure == "status":
            return httpx.Response(404, json={"error": "model not found"})
        return httpx.Response(200, content=b"not json")

    result = asyncio.run(VlmService(transport=httpx.MockTransport(handler)).warm_up())
    assert result["status"] == "failed"


def test_an_old_8_character_code_is_renewed(tmp_path):
    import pairing
    (tmp_path / pairing.CODE_NAME).write_text("ABCDEFGH" + chr(10), encoding="ascii")
    code = pairing.ensure_code(tmp_path)
    assert len(code) == 12 and pairing.CODE.fullmatch(code)
    assert pairing.ensure_code(tmp_path) == code


def test_keep_alive_digits_go_to_ollama_as_a_number():
    from vlm_service import ollama_keep_alive
    assert ollama_keep_alive("-1") == -1 and ollama_keep_alive(" 300 ") == 300
    assert ollama_keep_alive("10m") == "10m" and ollama_keep_alive("-1m") == "-1m"


# --- streaming, llama-server ---------------------------------------------

def ollama_stream(*pieces, done_reason="stop"):
    """Ollama's /api/chat stream: one JSON object per line, the last done."""
    import json
    lines = [json.dumps({"message": {"content": piece}, "done": False}) for piece in pieces]
    lines.append(json.dumps({"message": {"content": ""}, "done": True, "done_reason": done_reason,
                             "load_duration": 0, "prompt_eval_count": 300, "eval_count": 40}))
    return httpx.Response(200, content=("\n".join(lines) + "\n").encode())


def llama_stream(*pieces, finish="stop"):
    """llama-server's OpenAI-compatible stream: server-sent events."""
    import json
    events = [{"choices": [{"delta": {"content": piece}, "finish_reason": None}]} for piece in pieces]
    events.append({"choices": [{"delta": {}, "finish_reason": finish}],
                   "timings": {"prompt_n": 560, "prompt_ms": 300.5, "predicted_n": 12, "predicted_ms": 100.0,
                               "cache_n": 280}})
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


NDJSON = {"Accept": "application/x-ndjson"}


def ndjson(result):
    import json
    assert result.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in result.text.splitlines()]


def test_stream_sends_each_kept_sentence_then_the_result():
    import vlm_answer_filter
    unsafe_rule = vlm_answer_filter.clean("Идите прямо.").dropped[0][1]

    async def check(client, service):
        fields = {**request_fields("stream-1"), "task": "describe"}
        result = await client.post("/vlm/describe", data=fields, headers=NDJSON,
                                   files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 200
        events = ndjson(result)
        assert [event["type"] for event in events] == ["start", "sentence", "sentence", "done"]
        assert events[0]["request_id"] == "stream-1" and events[0]["captured_at"] == fields["captured_at"]
        assert [event["text"] for event in events[1:3]] == ["На снимке: слева стоит машина.", "Справа дерево."]
        done = events[-1]
        assert done["description"] == "На снимке: слева стоит машина. Справа дерево."
        assert done["server_filter_rules"] == [unsafe_rule] and done["first_sentence_ms"] >= 0
        assert done["timings"]["prompt_tokens"] == 300 and not service.jobs and not service._lock.locked()
    run_check(check, lambda request: ollama_stream("Слева стоит ", "машина. Идите", " прямо. Справа", " дерево."))


def test_first_sentence_leaves_before_the_model_finishes():
    import json
    release = asyncio.Event()

    async def body():
        yield (json.dumps({"message": {"content": "Слева стул. Спра"}, "done": False}) + "\n").encode()
        await release.wait()
        yield (json.dumps({"message": {"content": "ва стол."}, "done": True, "done_reason": "stop"}) + "\n").encode()

    async def run():
        service = VlmService(settings=VlmSettings(),
                             transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body())))
        events = await service.stream(image=jpeg(), question="Опиши", request_id="s1",
                                      captured_at=datetime.now(timezone.utc), owner="127.0.0.1")
        assert (await anext(events))["type"] == "start"
        assert await asyncio.wait_for(anext(events), 5) == {"type": "sentence", "text": "На снимке: слева стул."}
        assert not release.is_set()  # the model is still writing
        release.set()
        rest = [event async for event in events]
        assert rest[0] == {"type": "sentence", "text": "Справа стол."} and rest[1]["type"] == "done"
        assert not service._lock.locked() and not service.jobs
    asyncio.run(run())


def test_a_sentence_cut_by_the_token_limit_is_not_spoken():
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 200
        assert result.json()["description"] == "На снимке: слева стул."
        assert result.json()["cut_sentence"] is True and result.json()["done_reason"] == "length"
    run_check(check, lambda request: ollama_stream("Слева стул. Справа стол и", done_reason="length"))


def test_only_a_cut_sentence_is_unavailable():
    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 503
    run_check(check, lambda request: ollama_stream("Слева стоит стул и", done_reason="length"))


def test_a_description_stops_the_model_at_the_sentence_limit():
    async def check(client, _):
        fields = {**request_fields("limit"), "task": "describe"}
        result = await client.post("/vlm/describe", data=fields, headers=NDJSON,
                                   files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        events = ndjson(result)
        assert [e["text"] for e in events if e["type"] == "sentence"] == [
            "На снимке: слева стул.", "Справа стол.", "Впереди дверь."]
        done = events[-1]
        assert done["description"] == "На снимке: слева стул. Справа стол. Впереди дверь."
        assert done["server_filter_rules"] == ["sentence_limit"]
        assert done["done_reason"] is None  # stopped after the third sentence, not finished
    run_check(check, lambda request: ollama_stream("Слева стул. Справа стол. ", "Впереди дверь. На ",
                                                   "стене картина. Пол серый."))


def test_the_task_selects_the_filter_rules():
    # Distances are dropped from descriptions but kept in text read from signs.
    async def check(client, _):
        fields = {**request_fields(), "task": "read"}
        result = await client.post("/vlm/describe", data=fields, files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.json()["description"] == "На вывеске написано «Аптека 50 м»."
        fields = {**request_fields("bad-task"), "task": "drive"}
        assert (await client.post("/vlm/describe", data=fields,
                                  files={"image": ("f.jpg", jpeg(), "image/jpeg")})).status_code == 422
    run_check(check, lambda request: ollama_stream("На вывеске написано «Аптека 50 м»."))


@pytest.mark.parametrize("kind,status", [("unavailable", 503), ("unsafe", 503), ("timeout", 504)])
def test_stream_errors_arrive_in_band(kind, status):
    def handler(request):
        if kind == "unavailable":
            return httpx.Response(500)
        if kind == "timeout":
            raise httpx.ReadTimeout("slow")
        return ollama_stream("Путь свободен.")

    async def check(client, service):
        result = await client.post("/vlm/describe", data=request_fields(), headers=NDJSON,
                                   files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        events = ndjson(result)
        assert [event["type"] for event in events] == ["start", "error"] and events[1]["status"] == status
        assert not service.jobs and not service._lock.locked()
    run_check(check, handler)


def test_stream_is_busy_cancellable_and_releases_the_slot():
    ready, gate = asyncio.Event(), asyncio.Event()

    async def handler(request):
        if not gate.is_set():
            ready.set()
            await gate.wait()
        return ollama_stream("Слева стул.")

    async def check(client, service):
        async def post(request_id, headers=NDJSON):
            return await client.post("/vlm/describe", data=request_fields(request_id), headers=headers,
                                     files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        first = asyncio.create_task(post("first"))
        await ready.wait()
        assert (await post("second")).status_code == 429
        assert (await post("second-json", headers={})).status_code == 429
        assert (await client.delete("/vlm/requests/first")).json()["cancelled"] is True
        events = ndjson(await first)
        assert events[-1] == {"type": "error", "status": 499, "detail": "Request cancelled"}
        assert not service.jobs and not service._lock.locked()
        gate.set()
        assert ndjson(await post("third"))[-1]["type"] == "done"
    run_check(check, handler)


def test_llama_engine_sends_an_openai_request_and_reads_its_stream():
    import json
    seen = []

    def handler(request):
        seen.append((request.url.port, request.url.path, json.loads(request.content)))
        return llama_stream("Впереди ", "лестница.")

    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.status_code == 200
        body = result.json()
        assert body["description"] == "На снимке: впереди лестница." and body["engine"] == "llama"
        assert body["timings"] == {"prompt_eval_ms": 300.5, "eval_ms": 100.0, "prompt_tokens": 560,
                                   "eval_tokens": 12, "cached_tokens": 280}
    run_check(check, handler, settings=VlmSettings(engine="llama"))
    ((port, path, data),) = seen
    assert (port, path) == (11435, "/v1/chat/completions")
    assert data["stream"] is True and data["max_tokens"] == 160 and data["seed"] == 7
    image, text = data["messages"][1]["content"]
    assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert text == {"type": "text", "text": "Опиши окружение"}


def test_llama_health_asks_the_server_not_ollama():
    def handler(request):
        assert request.url.path == "/health" and request.url.port == 11435
        return httpx.Response(200, json={"status": "ok"})
    health = asyncio.run(VlmService(settings=VlmSettings(engine="llama"), transport=httpx.MockTransport(handler)).health())
    assert health["vlm_available"] is True and health["engine"] == "llama"


def test_settings_reject_unknown_engines_and_remote_llama_servers():
    with pytest.raises(ValueError):
        VlmSettings(engine="vllm")
    with pytest.raises(ValueError):
        VlmSettings(engine="llama", llama_url="http://192.168.1.5:11435")
    with pytest.raises(ValueError):
        VlmSettings(image_tokens=16)


def _ollama_store(root, model=b"gguf", projector=b"mmproj"):
    import json
    blobs = root / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "sha256-aa").write_bytes(model)
    (blobs / "sha256-bb").write_bytes(projector)
    manifest = root / "manifests" / "registry.ollama.ai" / "library" / "qwen3-vl" / "2b-instruct"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"layers": [
        {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:aa"},
        {"mediaType": "application/vnd.ollama.image.projector", "digest": "sha256:bb"},
        {"mediaType": "application/vnd.ollama.image.license", "digest": "sha256:cc"}]}), encoding="utf-8")


def test_llama_runner_finds_ollama_files_and_builds_the_command(tmp_path):
    import llama_runner
    _ollama_store(tmp_path / "models")
    server = tmp_path / "ollama" / "llama-server.exe"
    (server.parent / "cuda_v13").mkdir(parents=True)
    server.write_bytes(b"exe")
    env = {"OLLAMA_MODELS": str(tmp_path / "models"), "VLM_LLAMA_SERVER": str(server)}
    files = llama_runner.find_files("qwen3-vl:2b-instruct", env)
    assert files.model.name == "sha256-aa" and files.mmproj.name == "sha256-bb"
    assert files.libs == server.parent / "cuda_v13"
    command = llama_runner.command(files, "http://127.0.0.1:11435", num_ctx=2048, image_tokens=256)
    assert command[command.index("--image-min-tokens") + 1] == "256"
    assert command[command.index("--port") + 1] == "11435" and command[command.index("--host") + 1] == "127.0.0.1"
    assert llama_runner.find_files("qwen3-vl:4b", env) is None
    assert llama_runner.find_files("qwen3-vl:2b-instruct", {**env, "VLM_LLAMA_SERVER": str(tmp_path / "none")}) is None


def test_llama_runner_reuses_a_running_server_and_never_raises(tmp_path):
    import llama_runner
    healthy = httpx.MockTransport(lambda request: httpx.Response(200, json={"status": "ok"}))
    runner = llama_runner.LlamaServer(None, "http://127.0.0.1:11435", num_ctx=2048, image_tokens=256,
                                      transport=healthy, log_path=tmp_path / "log")
    assert asyncio.run(runner.start())["status"] == "reused" and runner.process is None
    down = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("down")))
    runner = llama_runner.LlamaServer(None, "http://127.0.0.1:11435", num_ctx=2048, image_tokens=256,
                                      transport=down, log_path=tmp_path / "log")
    assert asyncio.run(runner.start())["status"] == "failed"


def test_body_timeout_stops_at_the_end_of_the_body():
    # A streamed answer may last longer than the 5 s body timeout; only
    # receiving the request body is limited.
    async def run():
        messages = [{"type": "http.request", "body": b"x", "more_body": False}]
        waited = asyncio.Event()

        async def receive():
            if messages:
                return messages.pop(0)
            waited.set()
            return {"type": "http.disconnect"}

        async def app(scope, receive, send):
            assert (await receive())["type"] == "http.request"
            assert (await receive())["type"] == "http.disconnect"

        middleware = VlmNetworkAndBodyLimit(app, VlmSettings())
        await middleware({"type": "http", "path": "/vlm/describe", "headers": [(b"content-length", b"1")],
                          "client": ("127.0.0.1", 1)}, receive, None)
        assert waited.is_set()
    asyncio.run(run())


def test_raw_answer_is_the_served_request_without_the_filter():
    import json
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return ollama_stream("Слева стул. ", "Идите прямо.")

    service = VlmService(settings=VlmSettings(), transport=httpx.MockTransport(handler))
    answer = asyncio.run(service.raw(jpeg((800, 600)), "Куда мне идти?"))
    assert answer["raw"] == "Слева стул. Идите прямо." and answer["stop_reason"] == "stop"
    assert (answer["image_width"], answer["image_height"]) == (768, 576)  # prepare_jpeg, as served
    assert seen[0]["stream"] is True and seen[0]["messages"][1]["content"] == "Куда мне идти?"


def test_sampling_settings_reach_both_engines():
    import json
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return llama_stream("Впереди лестница.") if request.url.port == 11435 else ollama_stream("Впереди лестница.")

    async def check(client, _):
        assert (await client.post("/vlm/describe", data=request_fields(),
                                  files={"image": ("f.jpg", jpeg(), "image/jpeg")})).status_code == 200
    run_check(check, handler, settings=VlmSettings(engine="llama"))
    run_check(check, handler, settings=VlmSettings(presence_penalty=0.5, temperature=0.7))
    llama, ollama = seen
    assert (llama["presence_penalty"], llama["temperature"]) == (1.5, 0.15)
    assert (ollama["options"]["presence_penalty"], ollama["options"]["temperature"]) == (0.5, 0.7)
    with pytest.raises(ValueError):
        VlmSettings(presence_penalty=3)


def test_a_prompt_can_be_replaced_for_comparisons():
    payload = VlmService(settings=VlmSettings(), prompt="Старый промпт.")._payload(jpeg(), "Опиши.", max_tokens=5,
                                                                                 stream=False)
    assert payload["messages"][0] == {"role": "system", "content": "Старый промпт."}


def grounded_stream(evidence, phone=None, text=("На снимке машина. Справа ", "человек. Слева дерево.")):
    async def frame_evidence(jpeg_bytes):
        assert jpeg_bytes.startswith(bytes([0xFF, 0xD8]))  # the prepared frame
        return evidence

    events = []

    async def check(client, _):
        fields = {**request_fields("grounded"), **({"evidence": phone} if phone is not None else {})}
        result = await client.post("/vlm/describe", data=fields, headers=NDJSON,
                                   files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        events.extend(ndjson(result))
    run_check(check, lambda request: ollama_stream(*text), evidence=frame_evidence)
    return events


def test_a_sentence_naming_an_object_the_detector_did_not_see_is_not_spoken():
    events = grounded_stream({"car", "tree"})
    assert events[0]["type"] == "start" and events[0]["evidence"] == ["car", "tree"]
    assert [e["text"] for e in events if e["type"] == "sentence"] == ["На снимке машина.", "Слева дерево."]
    assert events[-1]["server_filter_rules"] == ["grounding_person"]
    assert events[-1]["evidence"] == ["car", "tree"]


def test_what_the_phone_saw_counts_too_and_unknown_names_are_ignored():
    events = grounded_stream({"car"}, phone="person, rocket")
    assert events[0]["evidence"] == ["car", "person"]
    assert len([e for e in events if e["type"] == "sentence"]) == 3


def test_without_any_detector_data_nothing_is_checked():
    events = grounded_stream(None)
    assert events[0]["evidence"] is None
    assert len([e for e in events if e["type"] == "sentence"]) == 3


def test_reading_text_is_never_checked_against_the_detector():
    async def frame_evidence(_):
        raise AssertionError("no detector run for reading")

    async def check(client, _):
        fields = {**request_fields("read"), "task": "read"}
        result = await client.post("/vlm/describe", data=fields, headers=NDJSON,
                                   files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        events = ndjson(result)
        assert events[0]["evidence"] is None
        assert [e["text"] for e in events if e["type"] == "sentence"] == ["Вывеска «Аптека», рядом человек."]
    run_check(check, lambda request: ollama_stream("Вывеска «Аптека», рядом человек."), evidence=frame_evidence)


def test_a_failing_detector_leaves_the_description_unchecked():
    async def broken(_):
        raise RuntimeError("CUDA out of memory")

    async def check(client, _):
        result = await client.post("/vlm/describe", data=request_fields(), files={"image": ("f.jpg", jpeg(), "image/jpeg")})
        assert result.json()["description"] == "На снимке: справа человек." and result.json()["evidence"] is None
    run_check(check, lambda request: ollama_stream("Справа человек."), evidence=broken)

