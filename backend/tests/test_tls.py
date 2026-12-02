import hashlib
import json
import ssl
from types import SimpleNamespace

import pytest

from lan_discovery import DiscoveryProtocol


def test_certificate_is_created_once_and_fingerprint_is_der_sha256(tmp_path):
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    from tls_cert import ensure_certificate, fingerprint

    cert_path, key_path, digest = ensure_certificate(tmp_path)
    der = x509.load_pem_x509_certificate(cert_path.read_bytes()).public_bytes(Encoding.DER)
    assert digest == hashlib.sha256(der).hexdigest()
    assert len(digest) == 64 and digest == digest.lower()

    # Reused on restart, so phones keep their pin.
    _, _, again = ensure_certificate(tmp_path)
    assert again == digest == fingerprint(cert_path)

    # uvicorn loads it through the standard ssl module.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)


class FakeTransport:
    def __init__(self):
        self.sent = []

    def sendto(self, data, address):
        self.sent.append((json.loads(data), address))


def reply(monkeypatch, tls_value):
    if tls_value is None:
        monkeypatch.delenv("VLM_TLS_SHA256", raising=False)
    else:
        monkeypatch.setenv("VLM_TLS_SHA256", tls_value)
    protocol = DiscoveryProtocol(SimpleNamespace(allowed_networks="192.168.0.0/16"), 8000)
    transport = FakeTransport()
    protocol.connection_made(transport)
    protocol.datagram_received(b"NAVI_VLM_DISCOVER " + b"a" * 32, ("192.168.1.20", 5000))
    assert len(transport.sent) == 1
    return transport.sent[0][0]


def test_discovery_announces_the_pin(monkeypatch):
    pin = "ab" * 32
    assert reply(monkeypatch, pin)["tls_sha256"] == pin
    assert reply(monkeypatch, pin.upper())["tls_sha256"] == pin


def test_discovery_without_tls_stays_legacy(monkeypatch):
    assert "tls_sha256" not in reply(monkeypatch, None)
    assert "tls_sha256" not in reply(monkeypatch, "not-a-fingerprint")
