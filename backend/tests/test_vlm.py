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


def run_check(check, handler=lambda request: response(), address="127.0.0.1", settings=None):
    async def run():
        service = VlmService(settings=settings, transport=httpx.MockTransport(handler))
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
        assert request.url.path == "/api/chat" and data["stream"] is False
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
        assert result.json()["ollama_http_ms"] >= 0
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
        assert result.json() == {"status": "ok", "vlm_available": available, "model": "qwen3-vl:2b-instruct"}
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
    assert payload["model"] == "qwen3-vl:2b-instruct" and payload["keep_alive"] == "10m"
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
