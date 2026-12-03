"""Self-signed TLS for the LAN server, verified by certificate pinning.

There is no public CA for a laptop on home Wi-Fi, so the phone pins the
certificate's SHA-256 instead of validating a chain:

* LAN discovery (UDP) announces the fingerprint next to the port, signed
  with the pairing code (pairing.py) the user typed into the phone;
* a manually entered address gets the same signed reply: the phone sends
  the discovery query straight to that IP.

So a machine that does not know the pairing code cannot get its own
certificate pinned, even at the very first contact.

Usage:  python tls_cert.py [cert_dir]   -> prints the fingerprint
"""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import socket
import sys
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / "certs"
CERT_NAME = "server.crt"
KEY_NAME = "server.key"
VALID_DAYS = 5 * 365


def fingerprint(cert_path: Path) -> str:
    """Lower-case hex SHA-256 of the DER certificate (what the app pins)."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    return hashlib.sha256(cert.public_bytes(Encoding.DER)).hexdigest()


def _lan_addresses() -> list[ipaddress.IPv4Address]:
    found = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = ipaddress.ip_address(info[4][0])
            if address.is_private and not address.is_loopback:
                found.add(address)
    except OSError:
        pass
    return sorted(found)


def ensure_certificate(directory: Path = DEFAULT_DIR) -> tuple[Path, Path, str]:
    """Create the key pair once and reuse it, so pins stay valid across restarts."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    directory.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = directory / CERT_NAME, directory / KEY_NAME
    if cert_path.is_file() and key_path.is_file():
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if cert.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30):
            return cert_path, key_path, fingerprint(cert_path)

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NaviSense LAN server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    alt_names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    alt_names += [x509.IPAddress(address) for address in _lan_addresses()]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    try:
        key_path.chmod(0o600)
    except OSError:
        pass
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path, fingerprint(cert_path)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR
    _, _, digest = ensure_certificate(target)
    print(digest)
