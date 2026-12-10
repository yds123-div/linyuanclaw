# -*- coding: utf-8 -*-
"""MCP 工具注册与调用的单元测试；用 MockTransport 模拟后端。"""

from __future__ import annotations

import json

import httpx
import pytest

from linyuanclaw_mcp.backend import Backend
from linyuanclaw_mcp.tools import register_all


class FakeMCP:
    def __init__(self):
        self.tools = {}
        self.prompts = {}

    def tool(self, name=None, description=None, **kwargs):
        def decorator(fn):
            self.tools[name or fn.__name__] = fn
            return fn

        return decorator

    def prompt(self, name=None, description=None, **kwargs):
        def decorator(fn):
            self.prompts[name or fn.__name__] = fn
            return fn

        return decorator


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    method = request.method
    if path == "/api/auth/token":
        return httpx.Response(200, json={"token": "tok"})
    if path == "/api/status":
        return httpx.Response(200, json={"running": False, "monitor_running": False})
    if path == "/api/ext/state":
        return httpx.Response(200, json={"external_active": True})
    if path in {
        "/api/ext/session/start",
        "/api/ext/session/heartbeat",
        "/api/ext/session/end",
    }:
        return httpx.Response(200, json={"ok": True, "external_active": True})
    if path == "/api/ext/scan":
        return httpx.Response(200, json={"ok": True, "has_unread": True, "result": {}})
    if path == "/api/ext/open-next":
        return httpx.Response(200, json={"ok": True, "opened": True})
    if path == "/api/ext/read-current":
        return httpx.Response(200, json={"ok": True, "contact_name": "张三", "messages": []})
    if path == "/api/ext/context":
        return httpx.Response(200, json={"ok": True, "transcript": "T", "latest_other": "在吗"})
    if path == "/api/ext/review":
        return httpx.Response(200, json={"ok": True, "passed": True})
    if path == "/api/ext/send":
        body = json.loads(request.content or b"{}")
        return httpx.Response(
            200,
            json={
                "ok": True,
                "sent": "hi",
                "verified": True,
                "hwnd": body.get("hwnd"),
            },
        )
    if path == "/api/ext/disengage":
        return httpx.Response(200, json={"ok": True, "disengaged": True})
    if path == "/api/ext/cooldown":
        return httpx.Response(200, json={"ok": True})
    if path == "/api/config":
        return httpx.Response(
            200,
            json={"vision_api_key": "sk-x", "chat_api_key": "", "model": "m"},
        )
    if path == "/api/memory/contacts":
        return httpx.Response(200, json={"contacts": ["张三"]})
    if path == "/api/memory/groups":
        return httpx.Response(200, json={"groups": []})
    if path.startswith("/api/memory/contact/") and method == "GET":
        return httpx.Response(200, json={"messages": []})
    if path == "/api/memory/all" and method == "DELETE":
        return httpx.Response(200, json={"ok": True, "deleted": True})
    if path == "/api/logs":
        return httpx.Response(200, json={"logs": [1, 2, 3]})
    if path == "/api/quit":
        return httpx.Response(200, json={"ok": True})
    return httpx.Response(404, json={"detail": "not found"})


def _build(monkeypatch, *, admin: bool = False):
    monkeypatch.setenv("LINYUANCLAW_MCP_ADMIN", "1" if admin else "0")
    fake = FakeMCP()
    backend = Backend(transport=httpx.MockTransport(_handler))
    register_all(fake, backend)
    return fake, backend


def _json(text: str):
    return json.loads(text)


def test_default_tool_surface(monkeypatch):
    fake, _ = _build(monkeypatch)
    expected = {
        "lc_status",
        "lc_scan_unread",
        "lc_open_next_unread",
        "lc_read_current_chat",
        "lc_build_context",
        "lc_review_reply",
        "lc_send_reply",
        "lc_disengage",
        "lc_api_call",
        "lc_logs_tail",
    }
    assert expected.issubset(fake.tools)
    assert "lc_admin_quit" not in fake.tools
    assert "mentor_skill" in fake.prompts


def test_status_and_scan(monkeypatch):
    fake, _ = _build(monkeypatch)
    status = _json(fake.tools["lc_status"]())
    assert status["ok"] is True
    assert status["status"]["running"] is False
    assert status["external"]["external_active"] is True

    scan = _json(fake.tools["lc_scan_unread"]())
    assert scan["has_unread"] is True


def test_context_review_send(monkeypatch):
    fake, _ = _build(monkeypatch)
    context = _json(fake.tools["lc_build_context"]("张三"))
    assert context["transcript"] == "T"

    review = _json(fake.tools["lc_review_reply"]("在", contact="张三"))
    assert review["passed"] is True

    sent = _json(
        fake.tools["lc_send_reply"](
            "hi", contact="张三", request_id="req-1", hwnd=12345
        )
    )
    assert sent["ok"] is True
    assert sent["sent"] == "hi"
    assert sent["hwnd"] == 12345


def test_api_call_redacts_config_keys(monkeypatch):
    fake, _ = _build(monkeypatch)
    data = _json(fake.tools["lc_api_call"]("/api/config"))
    assert data["ok"] is True
    assert data["data"]["vision_api_key"] == "***"
    assert data["data"]["chat_api_key"] == ""
    assert data["data"]["model"] == "m"


def test_api_call_blocks_danger_without_admin(monkeypatch):
    fake, _ = _build(monkeypatch)
    data = _json(fake.tools["lc_api_call"]("/api/quit", "POST"))
    assert data["ok"] is False
    assert data["error"] == "admin_required"


def test_api_call_unknown_route(monkeypatch):
    fake, _ = _build(monkeypatch)
    data = _json(fake.tools["lc_api_call"]("/api/does-not-exist"))
    assert data["ok"] is False
    assert data["error"] == "unknown_route"


def test_logs_tail(monkeypatch):
    fake, _ = _build(monkeypatch)
    data = _json(fake.tools["lc_logs_tail"](2))
    assert data["ok"] is True
    assert data["logs"] == [2, 3]
    assert data["total"] == 3


def test_memory_get(monkeypatch):
    fake, _ = _build(monkeypatch)
    data = _json(fake.tools["lc_memory_get"]("张三"))
    assert data["ok"] is True
    assert data["data"]["messages"] == []


def test_mentor_prompt_is_loaded(monkeypatch):
    fake, _ = _build(monkeypatch)
    text = fake.prompts["mentor_skill"]()
    assert isinstance(text, str)
    assert len(text) > 100


def test_admin_tools_registered_when_enabled(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    assert "lc_admin_quit" in fake.tools
    assert "lc_admin_api" in fake.tools
    assert "lc_admin_config_get" in fake.tools


def test_admin_requires_confirm_and_reason(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    missing = _json(fake.tools["lc_admin_quit"]())
    assert missing["error"] == "confirmation_required"

    no_reason = _json(fake.tools["lc_admin_quit"](confirm=True))
    assert no_reason["error"] == "reason_required"


def test_admin_api_calls_danger_route(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    data = _json(
        fake.tools["lc_admin_api"](
            "/api/quit", "POST", confirm=True, reason="测试"
        )
    )
    assert data["ok"] is True


def test_admin_api_rejects_safe_route(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    data = _json(
        fake.tools["lc_admin_api"](
            "/api/status", "GET", confirm=True, reason="测试"
        )
    )
    assert data["ok"] is False
    assert data["error"] in {"not_an_admin_route", "unknown_route"}


def test_admin_config_get_redacts_by_default(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    data = _json(
        fake.tools["lc_admin_config_get"](confirm=True, reason="检查")
    )
    assert data["data"]["vision_api_key"] == "***"


def test_admin_memory_delete_all(monkeypatch):
    fake, _ = _build(monkeypatch, admin=True)
    data = _json(
        fake.tools["lc_admin_memory_delete"](
            clear_all=True, confirm=True, reason="清理"
        )
    )
    assert data["ok"] is True
    assert data["deleted"] is True