from django.test import RequestFactory, SimpleTestCase, override_settings

from core.client_ip import TrustedProxyMiddleware, resolve


class ClientIpTests(SimpleTestCase):
    def test_forwarded_for_is_believed_only_from_trusted_proxies(self):
        trusted = ["127.0.0.1"]
        self.assertEqual(resolve("127.0.0.1", "203.0.113.5", trusted), "203.0.113.5")
        self.assertEqual(resolve("198.51.100.9", "203.0.113.5", trusted), "198.51.100.9")
        # A client-forged left entry is ignored: the proxy appended the real one.
        self.assertEqual(resolve("127.0.0.1", "1.2.3.4, 203.0.113.5", trusted), "203.0.113.5")
        self.assertEqual(resolve("127.0.0.1", "", trusted), "127.0.0.1")
        self.assertEqual(resolve("127.0.0.1", "junk", trusted), "127.0.0.1")
        self.assertEqual(resolve("127.0.0.1", "203.0.113.5", []), "127.0.0.1")

    @override_settings(TRUSTED_PROXIES=["127.0.0.1"])
    def test_middleware_rewrites_remote_addr(self):
        seen = {}
        middleware = TrustedProxyMiddleware(lambda request: seen.setdefault("ip", request.META["REMOTE_ADDR"]))
        middleware(RequestFactory().get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.5"))
        self.assertEqual(seen["ip"], "203.0.113.5")
