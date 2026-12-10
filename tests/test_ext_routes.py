# -*- coding: utf-8 -*-
"""外部编排端点（/api/ext/*）的单元测试；不依赖真实桌面。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.globals as G
from api import routes_ext
from api.manual_send import ManualSendError
from api.routes_ext import register_ext_routes


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(G, "is_running", False)
    monkeypatch.setattr(G, "processing", False)
    app = FastAPI()
    register_ext_routes(app)
    test_client = TestClient(app)
    test_client.post("/api/ext/session/start", json={})
    yield test_client
    test_client.post("/api/ext/session/end", json={})


def test_session_lease_and_state(client):
    assert routes_ext.is_external_active() is True
    state = client.get("/api/ext/state").json()
    assert state["external_active"] is True
    assert state["lease_expires_at"] > 0

    client.post("/api/ext/session/end", json={})
    assert routes_ext.is_external_active() is False


def test_scan_requires_lease(client):
    client.post("/api/ext/session/end", json={})
    resp = client.post("/api/ext/scan", json={})
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "external_session_required"


def test_scan_reports_unread(client, monkeypatch):
    class FakePoller:
        def __init__(self, interval_ms=10000):
            self.interval_ms = interval_ms

        def scan_once(self, **kwargs):
            return {
                "dots": [{"x": 1, "y": 2, "radius": 3}],
                "nav_badge": False,
                "error": "",
            }

    monkeypatch.setattr("detection.unread_poller.UnreadPoller", FakePoller)
    data = client.post("/api/ext/scan", json={}).json()
    assert data["ok"] is True
    assert data["has_unread"] is True
    assert data["result"]["dots"][0]["x"] == 1


def test_scan_maps_component_error_to_503(client, monkeypatch):
    class FakePoller:
        def __init__(self, interval_ms=10000):
            pass

        def scan_once(self, **kwargs):
            return {"dots": [], "nav_badge": False, "error": "components-not-ready"}

    monkeypatch.setattr("detection.unread_poller.UnreadPoller", FakePoller)
    resp = client.post("/api/ext/scan", json={})
    assert resp.status_code == 503
    assert resp.json()["error"] == "components-not-ready"


def test_open_next_returns_current_unread(client, monkeypatch):
    class FakeWindowHelper:
        def get_active_hwnd(self):
            return 123

    monkeypatch.setattr(G, "window_helper", FakeWindowHelper())
    monkeypatch.setattr(G, "current_unread_key", "key-1")
    monkeypatch.setattr(G, "current_unread_row_y", 88)
    monkeypatch.setattr(G, "current_unread_identity", "id-1")
    monkeypatch.setattr(
        "core.chat_recognizer._open_first_unread_chat", lambda: True
    )

    data = client.post("/api/ext/open-next", json={}).json()
    assert data["opened"] is True
    assert data["current_unread"]["key"] == "key-1"
    assert data["hwnd"] == 123


def test_open_next_temporarily_bypasses_stop_check(client, monkeypatch):
    class FakeWindowHelper:
        def get_active_hwnd(self):
            return 123

    class FakeExecutor:
        def __init__(self):
            self._stop_check = lambda: True

    executor = FakeExecutor()
    monkeypatch.setattr(G, "window_helper", FakeWindowHelper())
    monkeypatch.setattr(G, "rpa_executor", executor)
    seen = {}

    def fake_open():
        seen["stop"] = executor._stop_check()
        return True

    monkeypatch.setattr(
        "core.chat_recognizer._open_first_unread_chat", fake_open
    )

    data = client.post("/api/ext/open-next", json={}).json()
    assert data["opened"] is True
    assert seen["stop"] is False
    # 调用结束后恢复原来的停止检查
    assert executor._stop_check() is True


def test_read_current_chat(client, monkeypatch):
    monkeypatch.setattr("config_manager.get_config", lambda: {})
    monkeypatch.setattr(
        "core.chat_recognizer._recognize_current_chat",
        lambda c: {
            "contact_name": "张三",
            "is_group": False,
            "has_message": True,
            "messages": [{"role": "other", "text": "在吗"}],
        },
    )

    data = client.post("/api/ext/read-current", json={}).json()
    assert data["ok"] is True
    assert data["contact_name"] == "张三"
    assert data["messages"][0]["text"] == "在吗"


def test_read_current_sets_last_read_and_hwnd(client, monkeypatch):
    class FakeWindowHelper:
        def __init__(self):
            self.active = 0
            self.focused = []

        def set_active_hwnd(self, hwnd):
            self.active = hwnd

        def bring_to_front(self, hwnd):
            self.focused.append(hwnd)

        def get_active_hwnd(self):
            return self.active

    fake = FakeWindowHelper()
    monkeypatch.setattr(G, "window_helper", fake)
    monkeypatch.setattr("config_manager.get_config", lambda: {})
    monkeypatch.setattr(
        "core.chat_recognizer._recognize_current_chat",
        lambda c: {"contact_name": "张三", "is_group": False, "has_message": True, "messages": []},
    )

    data = client.post("/api/ext/read-current", json={"hwnd": 12345}).json()
    assert data["hwnd"] == 12345
    assert fake.active == 12345
    assert fake.focused == [12345]
    assert G.last_read_contact == "张三"
    assert G.last_read_hwnd == 12345


def test_read_current_screenshot_path_mode(client, monkeypatch, tmp_path):
    monkeypatch.setattr("config_manager.get_config", lambda: {})
    monkeypatch.setattr(
        "core.chat_recognizer._recognize_current_chat",
        lambda c: {"contact_name": "张三", "is_group": False, "has_message": True, "messages": []},
    )
    import numpy as np

    monkeypatch.setattr(
        "ai.vision_analyzer.capture_chat_image",
        lambda *args, **kwargs: np.zeros((4, 4, 3), dtype=np.uint8),
    )
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))

    data = client.post(
        "/api/ext/read-current",
        json={"include_screenshot": True, "screenshot_mode": "path"},
    ).json()
    assert "screenshot_b64" not in data
    path = data.get("screenshot_path")
    assert path
    from pathlib import Path

    assert Path(path).exists()
    assert Path(path).read_bytes().startswith(b"\x89PNG")


def test_context_combines_memory_state_and_knowledge(client, monkeypatch):
    monkeypatch.setattr(
        "ai.context_builder.build_reply_context",
        lambda contact, **kwargs: {
            "messages": [{"role": "other", "text": "在吗"}],
            "transcript": "T",
            "latest_other": "在吗",
            "dropped": 0,
        },
    )
    monkeypatch.setattr("ai.contact_state.get_state", lambda contact: {"stage": {"met": False}})
    monkeypatch.setattr("ai.rhythm.analyze_rhythm", lambda messages: {"score": 1})
    monkeypatch.setattr("ai.rhythm.build_rhythm_directive", lambda analysis: "D")
    monkeypatch.setattr("ai.chat_modes.get_active_knowledge_files", lambda: ["a.md"])
    monkeypatch.setattr(
        "ai.knowledge_retrieval.retrieve_for_mode",
        lambda messages, is_group=False, filenames=None: "KB",
    )

    data = client.post("/api/ext/context", json={"contact": "张三"}).json()
    assert data["transcript"] == "T"
    assert data["state"]["stage"]["met"] is False
    assert data["rhythm"]["directive"] == "D"
    assert data["knowledge"] == "KB"
    assert data["knowledge_files"] == ["a.md"]


def test_review_returns_passed(client, monkeypatch):
    monkeypatch.setattr(
        "ai.chat_memory.get_messages_for_contact",
        lambda contact, limit=20, is_group=False: [{"role": "other", "text": "在吗"}],
    )
    monkeypatch.setattr("ai.contact_state.get_state", lambda contact: {})
    monkeypatch.setattr(
        "ai.reply_guard.check_reply",
        lambda reply, state, latest, recent: {"ok": True, "reasons": []},
    )
    monkeypatch.setattr(
        "ai.reply_quality.analyze_reply",
        lambda reply, selected, messages: {"style": {"ok": True}},
    )

    data = client.post(
        "/api/ext/review", json={"reply": "在", "contact": "张三"}
    ).json()
    assert data["ok"] is True
    assert data["passed"] is True
    assert data["guard"]["reasons"] == []


def test_send_forwards_to_manual_send_with_policy(client, monkeypatch):
    calls = {}

    def fake_send(text, **kwargs):
        calls["text"] = text
        calls.update(kwargs)
        return {"ok": True, "sent": text, "verified": True}

    monkeypatch.setattr(routes_ext, "send_manual_reply", fake_send)
    data = client.post(
        "/api/ext/send",
        json={
            "text": "在",
            "contact": "张三",
            "request_id": "req-1",
            "reason": "测试",
            "hwnd": 12345,
        },
    ).json()
    assert data["ok"] is True
    assert calls["text"] == "在"
    assert calls["enforce_policy"] is True
    assert calls["request_id"] == "req-1"
    assert calls["hwnd"] == 12345


def test_send_maps_manual_send_error(client, monkeypatch):
    def fake_send(text, **kwargs):
        raise ManualSendError(409, {"error": "contact_mismatch", "current_contact": "李四"})

    monkeypatch.setattr(routes_ext, "send_manual_reply", fake_send)
    resp = client.post("/api/ext/send", json={"text": "在", "contact": "张三"})
    assert resp.status_code == 409
    assert resp.json()["error"] == "contact_mismatch"


def test_cooldown_uses_current_unread(client, monkeypatch):
    monkeypatch.setattr(G, "current_unread_key", "key-1")
    monkeypatch.setattr(G, "current_unread_identity", "id-1")
    recorded = []

    class FakeCooldown:
        def force_cooldown(self, key, seconds=None):
            recorded.append((key, seconds))

    monkeypatch.setattr("core.conversation_cooldown.get_cooldown", lambda: FakeCooldown())
    data = client.post("/api/ext/cooldown", json={"minutes": 5}).json()
    assert data["ok"] is True
    assert ("key-1", 300) in recorded
    assert ("id-1", 300) in recorded


def test_disengage_on_web_platform(client, monkeypatch):
    monkeypatch.setattr("config_manager.get_config", lambda: {"active_platform": "Soul网页"})
    called = []
    monkeypatch.setattr("core.chat_replier._is_web_config", lambda c: True)
    monkeypatch.setattr("core.chat_replier._disengage_web", lambda c: called.append(c))

    data = client.post("/api/ext/disengage", json={}).json()
    assert data["disengaged"] is True
    assert called