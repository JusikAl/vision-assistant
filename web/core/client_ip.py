"""Real client address behind a trusted reverse proxy.

Behind the documented setup (TLS proxy -> Waitress on 127.0.0.1) every request
has REMOTE_ADDR=127.0.0.1, so django-axes would lock out everyone after one
user's failed logins and the donation throttle would count all visitors as one.
X-Forwarded-For is only believed when the request comes from an address listed
in DJANGO_TRUSTED_PROXIES; anyone else could forge it.
"""
import functools
import ipaddress

from django.conf import settings

MAX_HOPS = 20


@functools.lru_cache(maxsize=8)
def _networks(values):
    return tuple(ipaddress.ip_network(value, strict=False) for value in values)


def _address(value):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def resolve(remote_addr, forwarded_for, trusted):
    """The right-most X-Forwarded-For entry that is not a trusted proxy.

    Proxies append the address they received the request from, so entries to
    the left of the first untrusted one may be forged by the client."""
    networks = _networks(tuple(trusted))
    peer = _address(remote_addr or "")
    if peer is None or not any(peer in network for network in networks):
        return remote_addr
    hops = [_address(part) for part in (forwarded_for or "").split(",")[-MAX_HOPS:]]
    if not hops or any(hop is None for hop in hops):
        return remote_addr  # Missing or malformed header: keep the proxy address.
    for hop in reversed(hops):
        if not any(hop in network for network in networks):
            return str(hop)
    return str(hops[0])  # Only trusted hops: the left-most is the client.


def client_ip(request):
    """For AXES_CLIENT_IP_CALLABLE; TrustedProxyMiddleware already resolved it."""
    return request.META.get("REMOTE_ADDR")


class TrustedProxyMiddleware:
    """Puts the real client address into REMOTE_ADDR for everything after it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        trusted = settings.TRUSTED_PROXIES
        if trusted:
            peer = request.META.get("REMOTE_ADDR", "")
            client = resolve(peer, request.META.get("HTTP_X_FORWARDED_FOR", ""), trusted)
            if client != peer:
                request.META["NAVI_PROXY_ADDR"] = peer
                request.META["REMOTE_ADDR"] = client
        return self.get_response(request)
