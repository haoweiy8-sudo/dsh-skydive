"""Cross-site request guard for the local control API.

LOCAL PATCH -- added 2026-12-20 from a DeepSeek Harness session; not part of upstream MiniSkydive.

The API drives the real desktop (``/v1/input/*``, ``/v1/session``, ``/v1/config``...) and has no
authentication, so without this guard any web page the user visits could POST to
``http://127.0.0.1:8790`` or open its WebSocket (CSRF / DNS rebinding) and take over the machine.

Rules (applied to every HTTP request and WebSocket handshake):

* the ``Host`` header must be an IP literal or ``localhost`` (blocks DNS-rebinding hostnames);
  extra LAN hostnames can be allowed with ``SKYDIVE_ALLOWED_HOSTS=name1,name2``;
* a browser ``Origin`` header, when present, must be the same origin as ``Host`` (the built-in
  ``/console`` and ``/phone`` pages keep working); ``Origin: null`` is rejected.

Non-browser clients (the Windows companion, curl, scripts) send no ``Origin`` and pass unchanged.
"""
from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_ALWAYS_ALLOWED_HOSTS = frozenset({"localhost", "testserver", "testclient"})


def _hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    if h.count(":") == 1:
        return h.rsplit(":", 1)[0]
    return h


def _extra_hosts() -> frozenset[str]:
    raw = os.environ.get("SKYDIVE_ALLOWED_HOSTS", "")
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())


def host_allowed(host_header: str) -> bool:
    name = _hostname(host_header)
    if name in _ALWAYS_ALLOWED_HOSTS or name in _extra_hosts():
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def origin_allowed(origin: str | None, host_header: str | None) -> bool:
    if origin is None:
        return True  # not a browser-initiated cross-site request
    o = origin.strip().lower()
    if not o or o == "null" or not host_header:
        return False
    parts = urlsplit(o)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    return parts.netloc == host_header.strip().lower()


class LocalOriginGuard:
    """Pure ASGI middleware enforcing the rules above for ``http`` and ``websocket`` scopes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            host: str | None = None
            origin: str | None = None
            for key, value in scope.get("headers") or []:
                if key == b"host":
                    host = value.decode("latin-1")
                elif key == b"origin":
                    origin = value.decode("latin-1")
            reason = None
            if host is not None and not host_allowed(host):
                reason = "host_not_allowed"
            elif not origin_allowed(origin, host):
                reason = "cross_origin_blocked"
            if reason is not None:
                if scope["type"] == "http":
                    await JSONResponse({"ok": False, "error": reason}, status_code=403)(scope, receive, send)
                else:
                    await send({"type": "websocket.close", "code": 1008, "reason": reason})
                return
        await self.app(scope, receive, send)
