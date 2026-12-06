# -*- coding: utf-8 -*-
"""聊天模式绑定知识库字段测试。"""
import json

from ai import chat_modes as cm


def test_active_mode_returns_bound_files(monkeypatch):
    monkeypatch.setattr(cm, "_MODES", {
        "撩妹模式": {"name": "撩妹模式", "knowledge_files": ["a.docx", "b.docx"]},
    })
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "撩妹模式")
    monkeypatch.setattr(cm, "_MODE_ENABLED", True)

    assert cm.get_active_knowledge_files() == ["a.docx", "b.docx"]


def test_no_active_mode_returns_empty(monkeypatch):
    monkeypatch.setattr(cm, "_MODES", {"撩妹模式": {"knowledge_files": ["a.docx"]}})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "")
    monkeypatch.setattr(cm, "_MODE_ENABLED", True)
    assert cm.get_active_knowledge_files() == []


def test_mode_disabled_returns_empty(monkeypatch):
    monkeypatch.setattr(cm, "_MODES", {"撩妹模式": {"knowledge_files": ["a.docx"]}})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "撩妹模式")
    monkeypatch.setattr(cm, "_MODE_ENABLED", False)
    assert cm.get_active_knowledge_files() == []


def test_string_binding_is_tolerated(monkeypatch):
    monkeypatch.setattr(cm, "_MODES", {"m": {"knowledge_files": "a.docx"}})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "m")
    monkeypatch.setattr(cm, "_MODE_ENABLED", True)
    assert cm.get_active_knowledge_files() == ["a.docx"]


def test_save_mode_cleans_and_dedupes_knowledge_files(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(cm, "_MODES_FILE", tmp_path / "chat_modes.json")
    monkeypatch.setattr(cm, "_MODES", {})
    monkeypatch.setattr(cm, "_ACTIVE_MODE", "")

    result = cm.save_mode("", {
        "name": "测试模式",
        "knowledge_files": [" a.docx ", "a.docx", "", "b.docx"],
        "enabled": True,
    })
    assert result["knowledge_files"] == ["a.docx", "b.docx"]

    saved = json.loads((tmp_path / "chat_modes.json").read_text(encoding="utf-8"))
    assert saved["modes"]["测试模式"]["knowledge_files"] == ["a.docx", "b.docx"]