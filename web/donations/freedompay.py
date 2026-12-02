"""FreedomPay (Kazakhstan) Merchant API client.

Implements only what the official docs describe
(https://freedompay.kz/docs-en/merchant-api/intro, .../pay, .../after-pay):

* every request and response is signed with ``pg_sig`` = MD5 (lowercase hex) of
  ``<called script>;<values of all fields sorted by name>;<secret_key>``,
  nested XML tags handled recursively, ``pg_salt`` is a random string;
* ``init_payment.php`` creates a payment and returns ``pg_redirect_url``;
* the store's Result URL receives ``pg_result`` (1 success, 0 failure,
  2 not completed) and must answer with signed XML ``pg_status`` ok/rejected/error;
* ``get_status3.php`` returns ``pg_payment_status`` (docs show ``success``).
"""
import hashlib
import hmac
import secrets
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx
from django.conf import settings

MAX_RESPONSE_BYTES = 64 * 1024


class FreedomPayError(Exception):
    """Provider unreachable, malformed or unsigned response, or an API error."""


def is_configured():
    api = urlsplit(settings.FREEDOMPAY_API_URL)
    public = urlsplit(settings.DONATIONS_PUBLIC_BASE_URL)
    return bool(settings.FREEDOMPAY_MERCHANT_ID and settings.FREEDOMPAY_SECRET_KEY
                and api.scheme == "https" and api.hostname and not api.username and not api.password
                and public.scheme == "https" and public.hostname and not public.username
                and not public.password and not public.query and not public.fragment)


def _values(pairs):
    out = []
    # sorted() is stable, so repeated names keep the order in which they appeared.
    for key, value in sorted(pairs, key=lambda item: item[0]):
        if key == "pg_sig":
            continue
        out.extend(_values(value) if isinstance(value, list) else [str(value)])
    return out


def signature(script, pairs, secret=None):
    raw = ";".join([script, *_values(pairs), secret if secret is not None else settings.FREEDOMPAY_SECRET_KEY])
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def verify(script, pairs):
    sigs = [value for key, value in pairs if key == "pg_sig" and isinstance(value, str)]
    salts = [value for key, value in pairs if key == "pg_salt" and isinstance(value, str) and value]
    if len(sigs) != 1 or not salts or not settings.FREEDOMPAY_SECRET_KEY:
        return False
    return hmac.compare_digest(sigs[0].lower(), signature(script, pairs))


def first(pairs, key, default=""):
    for name, value in pairs:
        if name == key and isinstance(value, str):
            return value
    return default


def new_salt():
    return secrets.token_hex(16)


def signed_pairs(script, fields):
    pairs = [(key, str(value)) for key, value in fields.items()] + [("pg_salt", new_salt())]
    return pairs + [("pg_sig", signature(script, pairs))]


def _element_pairs(element):
    return [(child.tag, _element_pairs(child) if len(child) else (child.text or "").strip()) for child in element]


def parse_xml(content):
    if len(content) > MAX_RESPONSE_BYTES or b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise FreedomPayError("unexpected response")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise FreedomPayError("malformed XML") from exc
    if root.tag != "response":
        raise FreedomPayError("unexpected XML root")
    return _element_pairs(root)


def reply_xml(script, status, description):
    """Signed answer to a Result URL call (pg_status: ok, rejected or error)."""
    pairs = signed_pairs(script, {"pg_status": status, "pg_description": description})
    body = ET.Element("response")
    for key, value in pairs:
        ET.SubElement(body, key).text = value
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(body, encoding="utf-8", xml_declaration=False)


def to_decimal(value):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def matches(donation, pairs):
    """The provider's data must describe exactly this donation."""
    payment_id = first(pairs, "pg_payment_id")
    if donation.provider_payment_id and payment_id != donation.provider_payment_id:
        return False
    if to_decimal(first(pairs, "pg_amount")) != donation.amount:
        return False
    currency = first(pairs, "pg_currency")
    if currency and currency != donation.currency:
        return False
    testing = first(pairs, "pg_testing_mode", None)
    if testing is not None and (testing == "1") != donation.is_test:
        return False
    return True


class FreedomPayClient:
    def __init__(self, transport=None):
        self.transport = transport

    def _call(self, script, fields):
        fields = {"pg_merchant_id": settings.FREEDOMPAY_MERCHANT_ID, **fields}
        try:
            with httpx.Client(base_url=settings.FREEDOMPAY_API_URL + "/", transport=self.transport,
                              timeout=httpx.Timeout(settings.FREEDOMPAY_TIMEOUT_SECONDS, connect=5),
                              follow_redirects=False) as client:
                response = client.post(script, data=dict(signed_pairs(script, fields)))
        except httpx.HTTPError as exc:
            raise FreedomPayError("provider unavailable") from exc
        if response.status_code != 200:
            raise FreedomPayError(f"HTTP {response.status_code}")
        pairs = parse_xml(response.content)
        if not verify(script, pairs):
            raise FreedomPayError("invalid response signature")
        if first(pairs, "pg_status") != "ok":
            raise FreedomPayError("provider error " + first(pairs, "pg_error_code", "unknown"))
        return pairs

    def init_payment(self, donation, *, result_url, success_url, failure_url, description):
        pairs = self._call("init_payment.php", {
            "pg_order_id": str(donation.pk),
            "pg_amount": format(Decimal(donation.amount).normalize(), "f"),
            "pg_currency": donation.currency,
            "pg_description": description,
            "pg_result_url": result_url,
            "pg_request_method": "POST",
            "pg_success_url": success_url,
            "pg_success_url_method": "GET",
            "pg_failure_url": failure_url,
            "pg_failure_url_method": "GET",
            "pg_language": "ru",
            "pg_lifetime": settings.FREEDOMPAY_PAYMENT_LIFETIME,
            "pg_testing_mode": "1" if donation.is_test else "0",
        })
        payment_id, redirect_url = first(pairs, "pg_payment_id"), first(pairs, "pg_redirect_url")
        url = urlsplit(redirect_url)
        if not payment_id or url.scheme != "https" or not url.hostname or url.username or url.password:
            raise FreedomPayError("missing payment id or unsafe redirect URL")
        return payment_id, redirect_url

    def get_status(self, payment_id):
        return self._call("get_status3.php", {"pg_payment_id": payment_id})
