"""Optional screenshots/HTMX browser QA via installed Chromium and Python CDP.

No Node, npm, browser download or Playwright runtime. Called by smoke_http.py.
"""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import httpx


class BrowserCapture:
    def __init__(self, root, base_url, session_cookie, suffix):
        import websocket  # Optional: requirements-dev.txt
        candidates = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
                      Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"]
        executable = next((path for path in candidates if path.is_file()), None)
        if not executable:
            raise RuntimeError("Install Chrome/Edge or omit --screenshots")
        self.root, self.base_url = root, base_url
        self.output = root / "docs" / "screenshots"
        self.output.mkdir(parents=True, exist_ok=True)
        self.sequence = 0
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        profile = root / "test-artifacts" / f"browser-profile-{suffix}"
        self.process = subprocess.Popen([str(executable), "--headless=new", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            endpoint = f"http://127.0.0.1:{port}"
            with httpx.Client(trust_env=False, timeout=3) as client:
                for _ in range(100):
                    try:
                        client.get(endpoint + "/json/version").raise_for_status()
                        break
                    except httpx.HTTPError:
                        time.sleep(.1)
                else:
                    raise RuntimeError("Browser debugging endpoint did not start")
                tab = client.put(endpoint + "/json/new?about:blank").json()
            self.ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=15, suppress_origin=True)
            self.call("Page.enable")
            self.call("Network.enable")
            self.call("Network.setCookie", {"name": "sessionid", "value": session_cookie,
                                            "url": base_url, "httpOnly": True, "sameSite": "Lax"})
            self.viewport(1440, 1100)
        except Exception:
            self.process.terminate()
            self.process.wait(timeout=10)
            raise

    def call(self, method, params=None):
        self.sequence += 1
        message_id = self.sequence
        self.ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        while True:
            result = json.loads(self.ws.recv())
            if result.get("id") == message_id:
                if "error" in result:
                    raise RuntimeError(f"CDP {method}: {result['error']}")
                return result.get("result", {})

    def viewport(self, width, height):
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 768})

    def evaluate(self, code):
        result = self.call("Runtime.evaluate", {"expression": code, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in result:
            raise RuntimeError(str(result["exceptionDetails"]))
        return result.get("result", {}).get("value")

    def navigate(self, path):
        self.call("Page.navigate", {"url": self.base_url + path})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.evaluate("document.readyState") == "complete" and self.evaluate("location.pathname") == path:
                self.evaluate("document.fonts.ready.then(() => true)")
                return
            time.sleep(.1)
        raise RuntimeError("Page load timed out: " + path)

    def screenshot(self, name, path=None):
        if path:
            self.navigate(path)
        metrics = self.call("Page.getLayoutMetrics")["cssContentSize"]
        result = self.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True,
            "clip": {"x": 0, "y": 0, "width": metrics["width"], "height": min(metrics["height"], 7000), "scale": 1}})
        (self.output / (name + ".png")).write_bytes(base64.b64decode(result["data"]))

    def check_htmx(self, image_path):
        self.navigate(image_path)
        assert self.evaluate("typeof htmx !== 'undefined'"), "HTMX not loaded"
        self.evaluate("document.querySelector('#analysis-results').textContent = 'Awaiting browser request'; document.querySelector('form[hx-post] button').click(); true")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.evaluate("document.querySelector('#analysis-results .status-success') !== null"):
                assert self.evaluate("location.pathname") == image_path
                return
            time.sleep(.1)
        raise RuntimeError("Browser HTMX inference update did not finish")

    def close(self):
        try:
            self.call("Browser.close")
        except Exception:
            pass
        self.ws.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=10)
