"""Real HTTP + PostgreSQL CRUD check. Default AI responses are explicit contract fixtures.

--live-ai uses the configured existing FastAPI instead; it must already be running.
Only the random smoke-test account and its own records/files are removed at exit.
"""
import argparse
from datetime import datetime
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class ContractAI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        parts = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
        fields = {p.get_param("name", header="content-disposition"): p for p in parts.iter_parts()}
        if self.path == "/detect":
            assert "file" in fields
            result = {"detections": [{"class_name": "person", "confidence": .91, "bbox": [10, 5, 100, 90]}],
                      "image_width": 200, "image_height": 100, "inference_ms": 12, "processing_ms": 17}
        elif self.path == "/vlm/describe":
            assert fields["image"].get_content_type() == "image/jpeg"
            assert datetime.fromisoformat(fields["captured_at"].get_content().strip()).tzinfo
            result = {"status": "success", "request_id": fields["request_id"].get_content().strip(),
                      "description": "На снимке человек рядом с дверью.", "model": "qwen3-vl:2b-instruct",
                      "processing_ms": 1020, "image_width": 200, "image_height": 100}
        else:
            self.send_error(404)
            return
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    import httpx
    from PIL import Image
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-ai", action="store_true")
    parser.add_argument("--screenshots", action="store_true", help="Optional Chromium screenshots and HTMX browser check")
    args = parser.parse_args()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from accounts.models import User
    from analyses.models import Analysis

    suffix = secrets.token_hex(8)
    email = f"smoke-{suffix}@example.test"
    password = secrets.token_urlsafe(25)
    env = os.environ.copy()
    env.update(DJANGO_DEBUG="true", DJANGO_ALLOWED_HOSTS="127.0.0.1,localhost", PYTHONUNBUFFERED="1")
    ai = None
    if not args.live_ai:
        ai = ThreadingHTTPServer(("127.0.0.1", 0), ContractAI)
        threading.Thread(target=ai.serve_forever, daemon=True).start()
        env["AI_BASE_URL"] = f"http://127.0.0.1:{ai.server_port}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    artifacts = ROOT / "test-artifacts"
    artifacts.mkdir(exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with (artifacts / "http-smoke.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
                                  cwd=ROOT, env=env, stdout=log, stderr=log, creationflags=flags)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=150, trust_env=False, follow_redirects=True) as client:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("Django stopped; inspect test-artifacts/http-smoke.log")
                    try:
                        response = client.get("/")
                        response.raise_for_status()
                        break
                    except httpx.ConnectError:
                        time.sleep(.1)
                else:
                    raise RuntimeError("Django startup timed out")

                def post(path, data=None, **kwargs):
                    result = client.post(path, data={**(data or {}), "csrfmiddlewaretoken": client.cookies["csrftoken"]}, **kwargs)
                    result.raise_for_status()
                    return result

                for path in ["/", "/accounts/login/", "/accounts/register/", "/static/css/app.css", "/static/vendor/bootstrap.min.css", "/static/vendor/htmx.min.js"]:
                    client.get(path).raise_for_status()
                post("/accounts/register/", {"username": f"smoke-{suffix}", "email": email, "password1": password, "password2": password})
                user = User.objects.get(email=email)
                assert not user.is_staff
                for path in ["/dashboard/", "/demo/", "/history/", "/experiments/", "/analytics/", "/profile/"]:
                    client.get(path).raise_for_status()
                assert client.post("/profile/", data={"username": "no-csrf"}).status_code == 403
                post("/profile/", {"username": f"smoke-{suffix}", "first_name": "HTTP", "last_name": "Smoke"})
                buffer = io.BytesIO()
                Image.new("RGB", (200, 100), "#5279ec").save(buffer, "PNG")
                response = post("/demo/", {"title": "HTTP smoke scene"}, files={"image": ("scene.png", buffer.getvalue(), "image/png")})
                image_path = response.url.path
                image_id = image_path.strip("/").split("/")[1]
                file = client.get(image_path + "file/")
                file.raise_for_status()
                assert file.content.startswith(b"\x89PNG") and file.headers["cache-control"] == "private, no-store"
                response = post("/experiments/new/", {"title": "HTTP experiment", "description": "Contract integration", "model_type": "vlm", "question": "Опиши снимок", "status": "draft"})
                experiment_path = response.url.path
                experiment_id = experiment_path.strip("/").split("/")[1]
                response = post(image_path + "analyze/", {"model_type": "both", "experiment": experiment_id}, headers={"HX-Request": "true"})
                assert "<!doctype" not in response.text
                analyses = list(Analysis.objects.filter(user=user))
                assert len(analyses) == 2
                if any(item.status != "success" for item in analyses):
                    raise AssertionError("AI did not succeed: " + "; ".join(item.error for item in analyses))
                assert next(item for item in analyses if item.model_type == "vlm").vlm_result.description
                assert "viewBox" in response.text
                for analysis in analyses:
                    client.get(f"/analyses/{analysis.pk}/").raise_for_status()
                    post(f"/analyses/{analysis.pk}/edit/", {"notes": "HTTP verified"})
                if args.screenshots:
                    from browser_capture import BrowserCapture
                    browser = BrowserCapture(ROOT, str(client.base_url).rstrip("/"), client.cookies["sessionid"], suffix)
                    try:
                        browser.screenshot("dashboard", "/dashboard/")
                        browser.screenshot("demo", "/demo/")
                        browser.check_htmx(image_path)
                        browser.screenshot("ai-result")
                        browser.screenshot("history", "/history/")
                        browser.screenshot("experiments", "/experiments/")
                        browser.screenshot("analytics", "/analytics/")
                        browser.screenshot("profile", "/profile/")
                        browser.screenshot("experiment-detail", experiment_path)
                        browser.viewport(390, 844)
                        browser.screenshot("mobile-demo", "/demo/")
                        assert browser.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile horizontal overflow"
                        browser.viewport(1440, 1100)
                        from django.contrib.auth.models import Group
                        user.is_staff = True
                        user.save(update_fields=["is_staff"])
                        user.groups.add(Group.objects.get(name="Admin"))
                        browser.screenshot("admin", "/operations/")
                        browser.screenshot("django-admin", "/admin/")
                        browser.call("Network.deleteCookies", {"name": "sessionid", "url": str(client.base_url)})
                        browser.screenshot("landing", "/")
                        browser.screenshot("login", "/accounts/login/")
                        browser.screenshot("register", "/accounts/register/")
                        print("PASS: Chromium rendered desktop/mobile pages and submitted a real HTMX request. Screenshots: docs/screenshots/.")
                    finally:
                        browser.close()
                post(experiment_path + "edit/", {"title": "Updated HTTP experiment", "description": "Updated", "model_type": "vlm", "question": "Что видно?", "status": "completed", "analyses": str(next(a.pk for a in analyses if a.model_type == "vlm"))})
                client.get("/analytics/").raise_for_status()
                post(experiment_path + "delete/")
                for analysis in analyses:
                    post(f"/analyses/{analysis.pk}/delete/")
                post(image_path + "edit/", {"title": "Renamed HTTP scene"})
                post(image_path + "delete/")
                assert client.get(image_path).status_code == 404
                post("/accounts/logout/")
                response = post("/accounts/login/", {"username": email, "password": password})
                assert response.url.path == "/dashboard/"
                post("/accounts/logout/")
                assert client.get("/dashboard/").url.path == "/accounts/login/"
                print("PASS: real HTTP, local static assets, CSRF, registration/login/logout, profile, image/result/experiment CRUD, private files, both AI contracts and PostgreSQL analytics.")
                print("AI mode: " + ("existing FastAPI (live inference)" if args.live_ai else "explicit local HTTP contract fixtures; no real inference"))
        finally:
            server.terminate()
            server.wait(timeout=10)
            User.objects.filter(email=email, username=f"smoke-{suffix}").delete()
            if ai:
                ai.shutdown()
                ai.server_close()


if __name__ == "__main__":
    main()
