"""Pairing code shared by the phone and this LAN server.

Anyone on the same Wi-Fi can answer a UDP broadcast, so the address and TLS
fingerprint from discovery are only trusted when they are signed with a code
the user typed into the phone once (start_server.ps1 prints it):

* discovery reply: ``auth = HMAC-SHA256(code, "navi-discovery-v1|nonce|port|tls_sha256")``;
* every HTTP request and the WebSocket handshake from the LAN:
  ``X-Navi-Token: HMAC-SHA256(code, "navi-lan-auth-v1")``.

Loopback clients (the website on this machine) need no token. Without a code
the server answers loopback only and stays silent to discovery.

Usage:  python pairing.py [cert_dir]   -> prints the code (created once)
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sys
from pathlib import Path

# No 0/O and 1/I: the code is read aloud and typed on a phone.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# 12 characters = 60 bits. One discovery reply overheard on the Wi-Fi lets
# anyone test guesses offline (the HMAC is fast); 8 characters (40 bits)
# fall to a single GPU, 60 bits do not in practice.
LENGTH = 12
CODE = re.compile(f"[{ALPHABET}]{{{LENGTH}}}")
DEFAULT_DIR = Path(__file__).resolve().parent / "certs"
CODE_NAME = "pairing_code.txt"
TOKEN_HEADER = b"x-navi-token"


def normalize(value: str | None) -> str | None:
    """'abcd-efgh-jklm ' -> 'ABCDEFGHJKLM'; None when it is not a valid code."""
    if not value:
        return None
    code = re.sub(r"[\s-]", "", value).upper()
    return code if CODE.fullmatch(code) else None


def generate() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))


def display(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def ensure_code(directory: Path = DEFAULT_DIR) -> str:
    """Create the code once and reuse it, so paired phones keep working."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / CODE_NAME
    if path.is_file():
        code = normalize(path.read_text(encoding="ascii", errors="ignore"))
        if code:
            return code
        # An old 8-character code is replaced: phones must be paired again.
        print("Pairing code renewed (now 12 characters): enter the new code "
              "on every phone.", file=sys.stderr)
    code = generate()
    path.write_text(code + "\n", encoding="ascii")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return code


def from_env() -> str | None:
    return normalize(os.getenv("NAVI_PAIRING_CODE"))


def _mac(code: str, message: str) -> str:
    return hmac.new(code.encode("ascii"), message.encode("ascii"), hashlib.sha256).hexdigest()


def auth_token(code: str) -> str:
    return _mac(code, "navi-lan-auth-v1")


def discovery_signature(code: str, nonce: str, port: int, tls_sha256: str) -> str:
    return _mac(code, f"navi-discovery-v1|{nonce}|{port}|{tls_sha256}")


def token_ok(code: str | None, presented: bytes | str | None) -> bool:
    if not code or not presented:
        return False
    if isinstance(presented, bytes):
        try:
            presented = presented.decode("ascii")
        except UnicodeDecodeError:
            return False
    return hmac.compare_digest(auth_token(code), presented.strip().lower())


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR
    print(ensure_code(target))
