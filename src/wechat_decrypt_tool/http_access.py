from __future__ import annotations

import os
import re
import secrets
import sys
from base64 import b64encode
from functools import cache
from ipaddress import IPv6Address, ip_address

from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .logging_config import install_sensitive_query_log_filter
from .runtime_settings import remote_calls_enabled


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _is_loopback(host: str) -> bool:
    try:
        address = ip_address(host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


def _development_origin() -> str | None:
    if os.environ.get("WECHAT_TOOL_STATIC_UI") == "1":
        return None
    url = os.environ.get("ELECTRON_START_URL", "").strip()
    if not url:
        host = os.environ.get("NUXT_HOST", "").strip()
        port = os.environ.get("NUXT_PORT", "").strip()
        url = f"http://{host}:{port}"
    match = re.fullmatch(r"(https?)://(localhost|127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?", url)
    if not match:
        return None
    scheme, host, port = match.groups()
    if int(port) > 65535:
        return None
    suffix = "" if int(port) == _DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{host}{suffix}"


def _server_origin(request: Request) -> str | None:
    server = request.scope.get("server")
    scheme = request.scope["scheme"]
    client = request.client
    if not server or not client or scheme not in _DEFAULT_PORTS:
        return None
    host, port = server
    remote = remote_calls_enabled()
    if not port or (not remote and not _is_loopback(client.host)):
        return None

    # Derive trusted authorities from the socket before consulting Host.
    if host == "localhost" or _is_loopback(host):
        hosts = {"localhost", "127.0.0.1", "[::1]"}
    elif remote:
        try:
            address = ip_address(host)
        except ValueError:
            return None
        if address.is_unspecified:
            return None
        hosts = {f"[{address}]" if address.version == 6 else str(address)}
    else:
        return None

    authority = request.headers.get("host", "").lower()
    name = authority.removesuffix(f":{port}")
    if name not in hosts or (name == authority and port != _DEFAULT_PORTS[scheme]):
        return None
    suffix = "" if port == _DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{name}{suffix}"


def _allowed(request: Request, dev_origin: str | None) -> bool:
    headers = request.headers
    if any(len(headers.getlist(name)) > 1 for name in ("host", "origin", "referer", "sec-fetch-site")):
        return False
    target = _server_origin(request)
    if not target:
        return False
    origin = headers.get("origin")
    if origin is None and "access-control-request-method" in headers:
        return False
    referer = headers.get("referer")
    site = headers.get("sec-fetch-site")
    # A development port on another computer belongs to that computer's user.
    if dev_origin and (not request.client or not _is_loopback(request.client.host)):
        dev_origin = None
    if site in {"cross-site", "same-site"}:
        if not dev_origin or origin != dev_origin or origin == target:
            return False
    elif site not in {None, "same-origin", "none"}:
        return False

    # Navigations and media loads can omit both Origin and Referer.
    if origin is None and referer is None:
        if site is not None:
            return True
        return not any(name.startswith("sec-fetch-") for name in headers)

    for source in (target, dev_origin):
        if not source or (origin is not None and origin != source):
            continue
        if referer is None or referer == source or referer.startswith(source + "/"):
            return True
    return False


class HttpAccess:
    def __init__(self, *, frozen: bool) -> None:
        # Consume credentials before native services or other child processes start.
        session = os.environ.pop("WECHAT_TOOL_DESKTOP_SESSION", None)
        self.remote_password = os.environ.pop("WECHAT_TOOL_REMOTE_PASSWORD", "")
        self.remote = remote_calls_enabled()
        self.desktop = frozen or session is not None
        self.dev_origin = None if self.remote or self.desktop else _development_origin()
        self.certfile = os.environ.get("WECHAT_TOOL_TLS_CERTFILE", "").strip()
        self.keyfile = os.environ.get("WECHAT_TOOL_TLS_KEYFILE", "").strip()
        self._bearer = b""
        self._basic = b""
        if session and re.fullmatch(r"[0-9a-f]{64}", session):
            self._bearer = b"Bearer " + session.encode("ascii")
        if self.remote and self.certfile and self.keyfile and re.fullmatch(r"[!-~]{32,128}", self.remote_password):
            self._basic = b"Basic " + b64encode(f"wcda:{self.remote_password}".encode("ascii"))

    def server_options(self) -> dict:
        if self.desktop and not self._bearer:
            raise RuntimeError("桌面会话无效，请通过桌面应用启动后端。")
        # Client address and HTTPS must describe the socket, even on loopback.
        options: dict = {"proxy_headers": False}
        if self.remote or self.desktop:
            # Spawned workers cannot inherit the consumed credentials.
            options["workers"] = 1
        if self.remote:
            if not self._basic:
                raise RuntimeError(
                    "远程模式需要 WECHAT_TOOL_REMOTE_PASSWORD（32 至 128 个可见 ASCII 字符）、"
                    "WECHAT_TOOL_TLS_CERTFILE 和 WECHAT_TOOL_TLS_KEYFILE。"
                )
            options.update(ssl_certfile=self.certfile, ssl_keyfile=self.keyfile)
        return options

    def deny(self, request: Request) -> JSONResponse | None:
        if (
            self.remote != remote_calls_enabled()
            or not _allowed(request, self.dev_origin)
            or (self.desktop and not self._bearer)
            or (self.remote and (not self._basic or request.scope["scheme"] != "https"))
        ):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)

        if self.desktop and request.client and _is_loopback(request.client.host):
            # The launcher and package smoke checks only need the fixed liveness response.
            if request.method == "GET" and request.scope["path"] == "/api/health":
                return None
            expected = self._bearer
            challenge = "Bearer"
        elif self.remote:
            expected = self._basic
            challenge = 'Basic realm="WCDA"'
        else:
            return None

        values = request.headers.getlist("authorization")
        if len(values) != 1 or not secrets.compare_digest(values[0].encode("latin-1"), expected):
            return JSONResponse(
                {"detail": "Unauthorized"}, status_code=401,
                headers={"WWW-Authenticate": challenge, "Cache-Control": "no-store"},
            )
        return None


@cache
def server_access() -> HttpAccess:
    return HttpAccess(frozen=bool(getattr(sys, "frozen", False)))


class HttpAccessMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.access = server_access()
        self.dev_origin = self.access.dev_origin
        self.app = CORSMiddleware(
            app,
            allow_origins=[self.dev_origin] if self.dev_origin else [],
            allow_methods=["GET", "HEAD", "POST", "PUT", "DELETE"],
            allow_headers=["Range", "X-WCDA-Perf-Trace", "X-WCDA-Perf-Sent-Ms"],
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            # Uvicorn can replace the logging configuration after import.
            install_sensitive_query_log_filter()
            denial = self.access.deny(Request(scope))
            if denial is not None:
                await denial(scope, receive, send)
                return
            if self.access.remote or self.access.desktop:
                scope["headers"] = [(k, v) for k, v in scope["headers"] if k.lower() != b"authorization"]
        await self.app(scope, receive, send)
