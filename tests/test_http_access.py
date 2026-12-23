from __future__ import annotations

import asyncio
import os
import secrets
from contextlib import closing

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from wechat_decrypt_tool.api import _SPAStaticFiles, app
from wechat_decrypt_tool.http_access import HttpAccess, HttpAccessMiddleware, server_access
from wechat_decrypt_tool.routers import admin, health, import_decrypted


BACKEND = "http://127.0.0.1:10392"
LOCAL = ("127.0.0.1", 52000)
OTHER_SITE = "https://other.example"


@pytest.fixture(autouse=True)
def access_environment():
    names = (
        "ELECTRON_START_URL", "NUXT_HOST", "NUXT_PORT",
        "WECHAT_TOOL_STATIC_UI", "WECHAT_TOOL_ALLOW_REMOTE_CALLS",
        "WECHAT_TOOL_DESKTOP_SESSION", "WECHAT_TOOL_REMOTE_PASSWORD",
        "WECHAT_TOOL_TLS_CERTFILE", "WECHAT_TOOL_TLS_KEYFILE",
    )
    previous = {name: os.environ.pop(name, None) for name in names}
    server_access.cache_clear()
    try:
        yield
    finally:
        server_access.cache_clear()
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@pytest.fixture
def client():
    # Entering TestClient as a context manager would start native services.
    with closing(TestClient(app, base_url=BACKEND, client=LOCAL)) as client:
        yield client


@pytest.mark.parametrize(
    ("method", "path", "headers"),
    [
        ("GET", "/api/health", {"Origin": OTHER_SITE}),
        ("GET", "/api/health", {"Host": "127.0.0.1"}),
        ("GET", "/api/health", {"Host": "127.0.0.1:3017"}),
        ("GET", "/api/health", {"Sec-Fetch-Site": "unknown"}),
        ("POST", "/api/health", {"Origin": OTHER_SITE}),
        ("OPTIONS", "/api/health", {"Origin": OTHER_SITE, "Access-Control-Request-Method": "POST"}),
        ("GET", "/api", {"Sec-Fetch-Site": "cross-site"}),
        ("GET", "/docs", {"Sec-Fetch-Site": "same-site"}),
        ("GET", "/openapi.json", {"Referer": OTHER_SITE + "/page"}),
        ("GET", "/api/health", {"Host": "other.example:10392"}),
        ("GET", "/api/health", {"Origin": "http://127.0.0.1:3000"}),
        ("GET", "/api/health", {"Origin": "http://localhost:10392"}),
        ("GET", "/api/health", {"Origin": "https://127.0.0.1:10392"}),
        ("GET", "/api/health", {"Origin": "null"}),
        ("GET", "/api/health", {"Origin": ""}),
        ("GET", "/api/health", {"Origin": BACKEND + "/page"}),
        ("GET", "/api/health", {"Origin": BACKEND, "Referer": OTHER_SITE}),
        ("GET", "/api/health", {"Origin": BACKEND, "Sec-Fetch-Site": "cross-site"}),
        ("GET", "/api/health", {"Host": "127.0.0.1:3000", "Origin": "http://127.0.0.1:3000"}),
        ("GET", "/api/health", {"Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}),
        ("GET", "/api/health", [("Origin", BACKEND), ("Origin", OTHER_SITE)]),
        ("GET", "/api/health", [("Host", "127.0.0.1:10392"), ("Host", "other.example")]),
        ("OPTIONS", "/api/health", {"Access-Control-Request-Method": "POST"}),
    ],
)
def test_untrusted_requests_stop_before_routing_or_preflight(client, method, path, headers):
    response = client.request(method, path, headers=headers)
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": BACKEND, "Referer": BACKEND + "/chat", "Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "image"},
        {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"},
    ],
)
def test_local_health_check_and_same_origin_ui(client, headers):
    response = client.get("/api/health", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.parametrize(
    ("url", "peer"),
    [
        ("http://localhost:11223", "127.0.0.1"),
        ("http://127.0.0.1", "::ffff:127.0.0.1"),
    ],
)
def test_same_origin_uses_the_listening_port(url, peer):
    with closing(TestClient(app, base_url=url, client=(peer, 52000))) as client:
        assert client.get("/docs", headers={"Origin": url}).status_code == 200


def test_only_trusted_pages_can_write_frontend_error_reports(client, caplog):
    path = "/api/admin/log-frontend-server-error"
    payload = {"status": 503, "message": "synthetic report"}
    denied = client.post(path, headers={"Origin": OTHER_SITE}, json=payload)
    assert denied.status_code == 403
    assert "synthetic report" not in caplog.text

    accepted = client.post(path, headers={"Origin": BACKEND}, json=payload)
    assert accepted.status_code == 200
    assert "synthetic report" in caplog.text


def test_ipv6_loopback_ui():
    # Starlette 0.46 TestClient splits the IPv6 literal at the first colon.
    async def open_docs():
        url = "http://[::1]:11223"
        transport = httpx.ASGITransport(app=app, client=("::1", 52000))
        async with httpx.AsyncClient(transport=transport, base_url=url) as client:
            return await client.get("/docs", headers={"Origin": url})

    assert asyncio.run(open_docs()).status_code == 200


@pytest.fixture
def web_app(tmp_path):
    (tmp_path / "index.html").write_text("local page", encoding="utf-8")
    web = FastAPI()
    web.add_middleware(HttpAccessMiddleware)
    web.include_router(health.router)
    web.include_router(admin.router)
    web.include_router(import_decrypted.router)
    (tmp_path / "clip.mp4").write_bytes(b"0123456789")
    web.mount("/", _SPAStaticFiles(directory=tmp_path, html=True))
    return web


def test_spa_fallback_requires_trusted_navigation(web_app):
    with TestClient(web_app, base_url=BACKEND, client=LOCAL) as client:
        assert client.get("/chat", headers={"Sec-Fetch-Site": "none"}).text == "local page"
        response = client.get("/chat", headers={"Sec-Fetch-Site": "cross-site"})
        assert response.status_code == 403
        assert "local page" not in response.text


@pytest.mark.parametrize(
    "config",
    [
        {"ELECTRON_START_URL": "http://localhost:3017/"},
        {"NUXT_HOST": "localhost", "NUXT_PORT": "3017"},
    ],
)
def test_only_the_configured_development_origin_gets_cors(web_app, config):
    os.environ.update(config)
    origin = "http://localhost:3017"
    headers = {"Origin": origin, "Sec-Fetch-Site": "cross-site"}
    with TestClient(web_app, base_url=BACKEND, client=LOCAL) as client:
        preflight = client.options("/api/health", headers={
            **headers,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-WCDA-Perf-Trace, X-WCDA-Perf-Sent-Ms",
        })
        response = client.get("/api/health", headers=headers)
        for result in (preflight, response):
            assert result.status_code == 200
            assert result.headers["access-control-allow-origin"] == origin
            assert "access-control-allow-credentials" not in result.headers
            assert "Origin" in result.headers["vary"]
        proxied = client.get("/api/health", headers={
            "Referer": origin + "/chat", "Sec-Fetch-Site": "same-origin",
        })
        assert proxied.status_code == 200
        assert client.get("/api/health", headers={
            "Referer": origin + "/chat", "Sec-Fetch-Site": "cross-site",
        }).status_code == 403
        assert client.get("/api/health", headers={"Origin": "http://localhost:3018"}).status_code == 403


@pytest.mark.parametrize(
    ("config", "origin"),
    [
        ({"ELECTRON_START_URL": OTHER_SITE + ":3017"}, OTHER_SITE + ":3017"),
        ({"NUXT_HOST": "0.0.0.0", "NUXT_PORT": "3017"}, "http://0.0.0.0:3017"),
        ({"NUXT_HOST": "localhost", "NUXT_PORT": "65536"}, "http://localhost:65536"),
        ({"NUXT_PORT": "3017"}, "http://localhost:3017"),
        ({"ELECTRON_START_URL": "http://localhost:3017", "WECHAT_TOOL_STATIC_UI": "1"}, "http://localhost:3017"),
    ],
)
def test_invalid_or_inactive_development_config_grants_no_access(web_app, config, origin):
    os.environ.update(config)
    with TestClient(web_app, base_url=BACKEND, client=LOCAL) as client:
        assert client.get("/api/health", headers={"Origin": origin}).status_code == 403


def test_remote_mode_does_not_trust_another_machines_development_port(web_app, remote_login):
    os.environ["ELECTRON_START_URL"] = "http://localhost:3017"
    with TestClient(web_app, base_url=REMOTE, client=PEER) as client:
        client.auth = remote_login
        assert client.get("/api/health").status_code == 200
        response = client.get("/api/health", headers={"Origin": "http://localhost:3017"})
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers


def test_remote_peer_cannot_use_a_local_host_by_default():
    with closing(TestClient(app, base_url=BACKEND, client=("192.0.2.8", 52001))) as client:
        assert client.get("/api/health").status_code == 403


REMOTE = "https://192.0.2.10:10392"
PEER = ("192.0.2.8", 52001)


@pytest.fixture
def remote_login(tmp_path):
    password = secrets.token_hex(32)
    os.environ.update(
        WECHAT_TOOL_ALLOW_REMOTE_CALLS="1",
        WECHAT_TOOL_REMOTE_PASSWORD=password,
        WECHAT_TOOL_TLS_CERTFILE=str(tmp_path / "cert.pem"),
        WECHAT_TOOL_TLS_KEYFILE=str(tmp_path / "key.pem"),
    )
    return httpx.BasicAuth("wcda", password)


def test_remote_mode_preserves_browser_and_host_checks(remote_login):
    with closing(TestClient(app.build_middleware_stack(), base_url=REMOTE, client=PEER)) as client:
        client.auth = remote_login
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"Origin": REMOTE}).status_code == 200
        assert client.get("/api/health", headers={"Origin": OTHER_SITE}).status_code == 403
        assert client.get("/docs", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.get("/api/health", headers={"Host": "other.example:10392"}).status_code == 403


@pytest.mark.parametrize("path", ["/", "/chat", "/docs", "/api", "/api/health"])
def test_remote_browser_needs_https_and_login(web_app, remote_login, path):
    with TestClient(web_app, base_url=REMOTE, client=PEER) as client:
        response = client.get(path)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic ")
        assert client.get(path, auth=("wcda", secrets.token_hex(32))).status_code == 401
        assert client.get(path, auth=remote_login, headers={"Origin": REMOTE}).status_code == 200
        cleartext = client.get(REMOTE.replace("https:", "http:") + path, auth=remote_login,
                               headers={"X-Forwarded-Proto": "https"})
        assert cleartext.status_code == 403
        assert "www-authenticate" not in cleartext.headers


def test_remote_without_credentials_fails_closed_even_on_loopback(web_app):
    os.environ["WECHAT_TOOL_ALLOW_REMOTE_CALLS"] = "1"
    with TestClient(web_app, base_url=REMOTE, client=PEER) as client:
        assert client.get("/api").status_code == 403
        assert client.get("/chat").status_code == 403
    with TestClient(web_app, base_url=BACKEND, client=LOCAL) as client:
        assert client.get("/api").status_code == 403


def test_desktop_only_serves_its_session(web_app, caplog):
    token = secrets.token_hex(32)
    os.environ["WECHAT_TOOL_DESKTOP_SESSION"] = token
    os.environ["ELECTRON_START_URL"] = "http://localhost:3017"
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(web_app, base_url=BACKEND, client=LOCAL) as client:
        assert client.get("/api/health").json()["status"] == "healthy"
        for path in ("/", "/chat", "/api", "/docs", "/openapi.json"):
            assert client.get(path).status_code == 401
            assert client.get(path, headers=auth).status_code == 200
        assert client.get("/api", headers={"Authorization": f"Bearer {secrets.token_hex(32)}"}).status_code == 401
        assert client.get("/api", headers=list(auth.items()) * 2).status_code == 401
        assert client.get("/api", headers={**auth, "Origin": "http://localhost:3017"}).status_code == 403
        assert client.get("/api", headers={**auth, "Sec-Fetch-Site": "same-site"}).status_code == 403
        assert client.get("/api/health", headers={"Origin": OTHER_SITE}).status_code == 403
        assert "WECHAT_TOOL_DESKTOP_SESSION" not in os.environ
        path = "/api/admin/log-frontend-server-error"
        payload = {"status": 503, "message": "synthetic desktop report"}
        assert client.post(path, json=payload).status_code == 401
        assert "synthetic desktop report" not in caplog.text
        assert client.post(path, json=payload, headers=auth).status_code == 200
        assert "synthetic desktop report" in caplog.text
        assert token not in caplog.text


@pytest.mark.parametrize("value", [None, "", "short"])
def test_packaged_startup_requires_a_session(value):
    if value is not None:
        os.environ["WECHAT_TOOL_DESKTOP_SESSION"] = value
    with pytest.raises(RuntimeError, match="桌面会话"):
        HttpAccess(frozen=True).server_options()


@pytest.mark.parametrize("missing", ["REMOTE_PASSWORD", "TLS_CERTFILE", "TLS_KEYFILE"])
def test_remote_startup_requires_every_setting(remote_login, missing):
    os.environ.pop("WECHAT_TOOL_" + missing)
    with pytest.raises(RuntimeError, match="远程模式"):
        server_access().server_options()


def test_remote_startup_uses_direct_tls(remote_login, tmp_path):
    assert server_access().server_options() == {
        "proxy_headers": False,
        "workers": 1,
        "ssl_certfile": str(tmp_path / "cert.pem"),
        "ssl_keyfile": str(tmp_path / "key.pem"),
    }
    assert "WECHAT_TOOL_REMOTE_PASSWORD" not in os.environ


def test_desktop_and_remote_credentials_are_not_interchangeable(web_app, remote_login):
    value = secrets.token_hex(32)
    os.environ["WECHAT_TOOL_DESKTOP_SESSION"] = value
    auth = {"Authorization": f"Bearer {value}"}
    with TestClient(web_app, base_url=REMOTE, client=PEER) as client:
        assert client.get("/api", headers=auth).status_code == 401
        assert client.get("/api", auth=remote_login).status_code == 200
    with TestClient(web_app, base_url="https://127.0.0.1:10392", client=LOCAL) as client:
        assert client.get("/api", auth=remote_login).status_code == 401
        assert client.get("/api", headers=auth).status_code == 200
        assert client.post("/api/admin/port", headers=auth, json={}).status_code == 403


@pytest.mark.parametrize("desktop", [True, False])
def test_same_origin_media_ranges_and_event_streams(web_app, tmp_path, desktop, request):
    if desktop:
        value = secrets.token_hex(32)
        os.environ["WECHAT_TOOL_DESKTOP_SESSION"] = value
        url, peer = BACKEND, LOCAL
    else:
        login = request.getfixturevalue("remote_login")
        url, peer = REMOTE, PEER
    with TestClient(web_app, base_url=url, client=peer) as client:
        client.headers.update({"Sec-Fetch-Site": "same-origin", "Referer": url + "/chat"})
        params = {"import_path": str(tmp_path / "absent")}
        assert client.get("/clip.mp4", headers={"Range": "bytes=2-5"}).status_code == 401
        assert client.get("/api/import_decrypted", params=params).status_code == 401
        if desktop:
            client.headers["Authorization"] = f"Bearer {value}"
        else:
            client.auth = login
        media = client.get("/clip.mp4", headers={"Range": "bytes=2-5"})
        assert media.status_code == 206
        assert media.content == b"2345"
        events = client.get("/api/import_decrypted", params=params, headers={"Accept": "text/event-stream"})
        assert events.status_code == 200
        assert events.headers["content-type"].startswith("text/event-stream")
        assert events.text.startswith("data: ") and "导入路径不存在" in events.text
