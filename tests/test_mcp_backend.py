# -*- coding: utf-8 -*-
"""MCP 适配层 M0：端口发现、脱敏、后端客户端。"""

import httpx
import pytest

from linyuanclaw_mcp import config
from linyuanclaw_mcp.backend import (
    Backend,
    BackendError,
    BackendUnavailable,
    redact,
)


def test_candidate_bases_env_first(monkeypatch):
    monkeypatch.setenv("LINYUANCLAW_API", "http://127.0.0.1:9999/")
    bases = config.candidate_bases()
    assert bases[0] == "http://127.0.0.1:9999"
    assert "http://127.0.0.1:9527" in bases


def test_candidate_bases_are_unique(monkeypatch):
    monkeypatch.setenv("LINYUANCLAW_API", "http://127.0.0.1:9527")
    bases = config.candidate_bases()
    assert bases.count("http://127.0.0.1:9527") == 1


def test_redact_nested_secret_fields():
    data = {
        "vision_api_key": "sk-vision",
        "chat_api_key": "",
        "nested": {"multimodal_api_key": "sk-mm", "model": "demo"},
        "list": [{"password": "p", "name": "n"}],
    }
    out = redact(data)
    assert out["vision_api_key"] == "***"
    assert out["chat_api_key"] == ""
    assert out["nested"]["multimodal_api_key"] == "***"
    assert out["nested"]["model"] == "demo"
    assert out["list"][0]["password"] == "***"
    assert out["list"][0]["name"] == "n"


def _mock_transport(*, status_payload=None, token="tok", fail_status=False):
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("authorization")))
        if request.url.path == "/api/status":
            if fail_status:
                raise httpx.ConnectError("backend down", request=request)
            return httpx.Response(200, json=status_payload or {"running": False})
        if request.url.path == "/api/auth/token":
            return httpx.Response(200, json={"code": 0, "token": token})
        return httpx.Response(404, json={"detail": "not found"})

    return httpx.MockTransport(handler), seen


def test_backend_status_uses_bearer_token():
    transport, seen = _mock_transport(status_payload={"running": False, "ai_ready": True})
    backend = Backend(transport=transport)
    try:
        assert backend.status()["ai_ready"] is True
        assert ("/api/status", "Bearer tok") in seen
    finally:
        backend.close()


def test_backend_raises_unavailable_when_all_ports_fail():
    transport, _ = _mock_transport(fail_status=True)
    backend = Backend(transport=transport)
    with pytest.raises(BackendUnavailable):
        backend.status()


def test_backend_raises_backend_error_on_4xx():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"running": False})
        return httpx.Response(404, json={"detail": "not found"})

    backend = Backend(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(BackendError) as excinfo:
            backend.get("/api/nope")
        assert excinfo.value.status == 404
    finally:
        backend.close()


def test_backend_skips_foreign_200_response(monkeypatch):
    monkeypatch.setattr(
        "linyuanclaw_mcp.backend.candidate_bases",
        lambda: ["http://127.0.0.1:9600", "http://127.0.0.1:9601"],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == 9600:
            return httpx.Response(200, json={"hello": "not linyuanclaw"})
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"running": False})
        return httpx.Response(200, json={"token": "tok"})

    backend = Backend(transport=httpx.MockTransport(handler))
    try:
        assert backend.status()["running"] is False
        assert backend.base_url == "http://127.0.0.1:9601"
    finally:
        backend.close()