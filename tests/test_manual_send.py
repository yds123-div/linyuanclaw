# -*- coding: utf-8 -*-
"""发送前联系人识别的回退逻辑。"""

import time

import core.globals as G
from api import manual_send


def _patch_ocr(monkeypatch, result: str) -> None:
    monkeypatch.setattr(
        "ai.vision_analyzer.capture_chat_image", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        "core.chat_recognizer._ocr_contact_name", lambda img: result
    )


def test_current_contact_falls_back_to_last_read(monkeypatch):
    _patch_ocr(monkeypatch, "")
    monkeypatch.setattr(G, "last_read_contact", "楠瓜")
    monkeypatch.setattr(G, "last_read_at", time.time())

    assert manual_send.current_contact("楠瓜") == "楠瓜"
    assert manual_send.current_contact("别人") == ""


def test_current_contact_fallback_expires(monkeypatch):
    _patch_ocr(monkeypatch, "")
    monkeypatch.setattr(G, "last_read_contact", "楠瓜")
    monkeypatch.setattr(G, "last_read_at", time.time() - 61)

    assert manual_send.current_contact("楠瓜") == ""


def test_current_contact_prefers_ocr(monkeypatch):
    _patch_ocr(monkeypatch, "真人")
    monkeypatch.setattr(G, "last_read_contact", "楠瓜")
    monkeypatch.setattr(G, "last_read_at", time.time())

    assert manual_send.current_contact("楠瓜") == "真人"