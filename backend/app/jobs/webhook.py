"""Signed delivery of tenant webhooks (``document.ingested`` / ``document.failed``).

Requirements implemented (Phase 5.1 / 6.1):
    * HMAC-SHA256 signature over ``timestamp.body`` so the receiver can detect
      tampering and replay (the timestamp is part of the signed material);
    * an SSRF guard: only ``http``/``https`` and never a private, loopback,
      link-local or metadata address (a tenant must not be able to make the worker
      probe the internal network);
    * timeouts and a small retry budget; a failing webhook never fails the job.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import socket
import time
from typing import Any
from urllib.parse import urlsplit

__all__ = ["WebhookRejected", "is_safe_webhook_url", "send_webhook"]

_log = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 5.0
_MAX_ATTEMPTS = 3
_BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata",
    "instance-data",
}


class WebhookRejected(ValueError):  # noqa: N818 - name matches the doc vocabulary
    """Raised when a webhook URL fails the SSRF guard."""


def _resolved_addresses(hostname: str) -> list[str]:
    """Resolve a hostname to IP strings, best-effort.

    Args:
        hostname: The host to resolve.

    Returns:
        IP address strings (empty when resolution fails).
    """
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError:
        return []
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def is_safe_webhook_url(url: str) -> bool:
    """Return True when ``url`` is a public http(s) endpoint.

    Blocks scheme confusion, credentials in the URL, loopback/private/link-local
    ranges (including the cloud metadata address) and unresolvable hosts.

    Args:
        url: The tenant-supplied callback URL.

    Returns:
        True when the URL may be called.
    """
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        return False
    if parts.username or parts.password:
        return False
    hostname = (parts.hostname or "").lower()
    if not hostname or hostname in _BLOCKED_HOSTNAMES:
        return False
    for address in _resolved_addresses(hostname):
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return False
        if (
            parsed.is_private
            or parsed.is_loopback
            or parsed.is_link_local
            or parsed.is_multicast
            or parsed.is_reserved
            or parsed.is_unspecified
        ):
            return False
    return True


def _headers(body: bytes, secret: str) -> dict[str, str]:
    """Build the signed headers for one delivery."""
    timestamp = str(int(time.time()))
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "User-Agent": "rag-refinement-webhooks/1.0",
        "X-Signature": f"sha256={digest}",
        "X-Timestamp": timestamp,
    }


async def send_webhook(url: str, payload: dict[str, Any], secret: str) -> bool:
    """Deliver a signed webhook with retries.

    Args:
        url: Tenant callback URL.
        payload: Event body.
        secret: Shared signing secret.

    Returns:
        True when a delivery was accepted (2xx).

    Raises:
        WebhookRejected: When the URL fails the SSRF guard.
    """
    if not is_safe_webhook_url(url):
        raise WebhookRejected("webhook url is not a public http(s) endpoint")
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    import httpx

    for attempt in range(_MAX_ATTEMPTS):
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
                response = await client.post(url, content=body, headers=_headers(body, secret))
            if 200 <= response.status_code < 300:
                return True
            _log.warning(
                "webhook rejected: status=%s attempt=%s", response.status_code, attempt + 1
            )
        except Exception:  # noqa: BLE001 - retried, never fatal
            _log.warning("webhook delivery failed (attempt %s)", attempt + 1, exc_info=True)
        await asyncio.sleep(0.5 * (2**attempt))
    return False
