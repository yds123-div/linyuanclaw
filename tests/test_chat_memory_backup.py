# -*- coding: utf-8 -*-
"""聊天记忆备份与骤降保护测试。"""
import json

import pytest

from ai import chat_memory as cm


def _contacts(n: int) -> dict:
    return {
        f"c{i}": [{"role": "other", "content": f"hi {i}", "timestamp": "2026-01-01T00:00:00"}]
        for i in range(n)
    }


def _count(path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    return len(data)


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    main = tmp_path / "chat_memory.json"
    monkeypatch.setattr(cm, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(cm, "_MEMORY_FILE", main)
    monkeypatch.setattr(cm, "_MEMORY_BACKUP", tmp_path / "chat_memory.json.bak")
    monkeypatch.setattr(cm, "_MEMORY_DAILY_BACKUP", tmp_path / "chat_memory.json.daily.bak")
    monkeypatch.setattr(cm, "_MEMORY", _contacts(3))
    monkeypatch.setattr(cm, "_LAST_SAVED_COUNT", 3)
    monkeypatch.setattr(cm, "_BACKUP_COUNTS", {})
    return cm


def test_save_writes_and_daily_backups(mem, tmp_path):
    mem.save_memory()
    assert _count(tmp_path / "chat_memory.json") == 3
    # 第一次写入时旧文件不存在，不产生备份
    assert not (tmp_path / "chat_memory.json.bak").exists()

    mem.save_memory()
    assert (tmp_path / "chat_memory.json.daily.bak").is_file()
    assert _count(tmp_path / "chat_memory.json.daily.bak") == 3


def test_contact_drop_backs_up_old_file(mem, tmp_path):
    mem.save_memory()
    mem._MEMORY = {}
    mem.save_memory()

    assert _count(tmp_path / "chat_memory.json") == 0
    assert _count(tmp_path / "chat_memory.json.bak") == 3
    assert _count(tmp_path / "chat_memory.json.daily.bak") == 3


def test_smaller_backup_is_not_overwritten_by_degraded_file(mem, tmp_path):
    mem.save_memory()
    mem._MEMORY = {}
    mem.save_memory()

    # 当前文件已变成 0；再写入 1 个联系人，不应冲掉 3 个联系人的 .bak
    mem._MEMORY = _contacts(1)
    mem.save_memory()
    assert _count(tmp_path / "chat_memory.json.bak") == 3
    assert _count(tmp_path / "chat_memory.json") == 1