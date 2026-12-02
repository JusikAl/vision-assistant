"""Bounded LAN discovery: one UDP query, no subnet scan, no external service."""
import asyncio
import ipaddress
import json
import logging
import os
import re
import time

TLS_FINGERPRINT = re.compile(r"[a-f0-9]{64}")


class DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, settings, port):
        self.networks = [ipaddress.ip_network(n.strip(), strict=False) for n in settings.allowed_networks.split(",")]
        self.port = port
        self.last_reply = {}  # bounded per-source rate limit

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        if len(data) > 100 or not re.fullmatch(rb"NAVI_VLM_DISCOVER [a-f0-9]{32}", data):
            return
        host = ipaddress.ip_address(address[0])
        if not any(host in network for network in self.networks):
            return
        now = time.monotonic()
        if now - self.last_reply.get(address[0], -10) < 1:
            return
        if len(self.last_reply) >= 256:
            self.last_reply.clear()
        self.last_reply[address[0]] = now
        reply = {"service": "navi-vlm-v1", "port": self.port, "nonce": data.decode().split()[1]}
        # Pin for the phone: it then accepts only this certificate (see tls_cert.py).
        tls = os.getenv("VLM_TLS_SHA256", "").strip().lower()
        if TLS_FINGERPRINT.fullmatch(tls):
            reply["tls_sha256"] = tls
        self.transport.sendto(json.dumps(reply).encode(), address)


async def start_discovery(settings):
    if os.getenv("VLM_DISCOVERY", "false").lower() != "true":
        return None
    try:
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: DiscoveryProtocol(settings, int(os.getenv("VLM_HTTP_PORT", "8000"))),
            local_addr=("0.0.0.0", int(os.getenv("VLM_DISCOVERY_PORT", "8001"))))
        return transport
    except OSError:
        logging.getLogger("uvicorn.error").exception("LAN discovery unavailable; use manual IP:port")
        return None
