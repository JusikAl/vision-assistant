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


def replies(monkeypatch, tls_value, code="ABCDEFGHJKLM"):
    if tls_value is None:
        monkeypatch.delenv("VLM_TLS_SHA256", raising=False)
    else:
        monkeypatch.setenv("VLM_TLS_SHA256", tls_value)
    protocol = DiscoveryProtocol(SimpleNamespace(allowed_networks="192.168.0.0/16", pairing_code=code), 8000)
    transport = FakeTransport()
    protocol.connection_made(transport)
    protocol.datagram_received(b"NAVI_VLM_DISCOVER " + b"a" * 32, ("192.168.1.20", 5000))
    return [data for data, _ in transport.sent]


def test_discovery_announces_the_pin_signed_with_the_pairing_code(monkeypatch):
    from pairing import discovery_signature

    pin = "ab" * 32
    for value in (pin, pin.upper()):
        [data] = replies(monkeypatch, value)
        assert data["tls_sha256"] == pin
        assert data["auth"] == discovery_signature("ABCDEFGHJKLM", "a" * 32, 8000, pin)


def test_discovery_is_silent_without_tls_or_pairing_code(monkeypatch):
    assert replies(monkeypatch, None) == []
    assert replies(monkeypatch, "not-a-fingerprint") == []
    assert replies(monkeypatch, "ab" * 32, code="") == []
