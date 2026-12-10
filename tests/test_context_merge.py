# -*- coding: utf-8 -*-
"""OCR 窗口 → 权威记忆 的合并/排序测试。"""
from collections import defaultdict

import pytest

from ai import chat_memory as cm


@pytest.fixture()
def mem(monkeypatch):
    monkeypatch.setattr(cm, "_MEMORY", defaultdict(list))
    monkeypatch.setattr(cm, "_GROUP_MEMORY", defaultdict(list))
    monkeypatch.setattr(cm, "_MEMORY_FILE", None)
    monkeypatch.setattr(cm, "save_memory", lambda: None)
    monkeypatch.setattr(cm, "save_group_memory", lambda: None)
    monkeypatch.setattr(cm, "_max_messages_per_contact", lambda: 5000)
    return cm


def _other(text, ts="2026-12-09T15:00:00"):
    return {"role": "other", "content": text, "timestamp": ts}


def _self(text, ts="2026-12-09T15:01:00", source="bot"):
    return {"role": "self", "content": text, "timestamp": ts, "source": source}


def test_out_of_order_new_other_is_appended_to_tail(mem):
    """15:26 trace 的真实 bug：最新消息被 OCR 排到最前面。"""
    mem._MEMORY["呵呵"] = [
        _other("都有点，冷得我想早点钻被窝"),
        _self("行，回家就躺，你晚上吃啥呀"),
        _other("晚上，可能吃泡面？"),
    ]
    ocr = [
        _other("旧感冒还没好"),
        _other("都有点，冷得我想早点钻被窝"),
        _self("行，回家就躺，你晚上吃啥呀"),
        _other("晚上，可能吃泡面？"),
    ]
    result = mem.merge_ocr_messages("呵呵", ocr)

    assert result["order_conflict"] is True
    assert [m["content"] for m in result["added"]] == ["旧感冒还没好"]
    assert mem._MEMORY["呵呵"][-1]["content"] == "旧感冒还没好"
    assert mem._MEMORY["呵呵"][-2]["content"] == "晚上，可能吃泡面？"


def test_partial_window_does_not_duplicate(mem):
    mem._MEMORY["c"] = [
        _other("A"),
        _self("B"),
        _other("C"),
    ]
    result = mem.merge_ocr_messages("c", [_self("B"), _other("C")])
    assert result["added"] == []
    assert [m["content"] for m in mem._MEMORY["c"]] == ["A", "B", "C"]


def test_manual_self_is_inserted_between_anchors(mem):
    """人工发送的 self 消息不在记忆里，应按 OCR 锚点插到 A/B 之间。"""
    mem._MEMORY["c"] = [_other("A"), _other("B")]
    ocr = [_other("A"), _self("X", source="manual"), _other("B")]
    result = mem.merge_ocr_messages("c", ocr)
    assert [m["content"] for m in result["added"]] == ["X"]
    assert [m["content"] for m in mem._MEMORY["c"]] == ["A", "X", "B"]
    assert mem._MEMORY["c"][1]["source"] == "manual"


def test_manual_self_after_new_other_goes_to_tail(mem):
    """人工消息发生在新对方消息之后时，不能被插到新消息前面。"""
    mem._MEMORY["c"] = [_other("A")]
    ocr = [_other("A"), _other("B"), _self("X", source="manual")]
    result = mem.merge_ocr_messages("c", ocr)
    assert [m["content"] for m in result["added"]] == ["B", "X"]
    assert [m["content"] for m in mem._MEMORY["c"]] == ["A", "B", "X"]


def test_duplicate_short_messages_are_preserved(mem):
    """连续两条“好”不能因为内容相同被吞掉一条。"""
    mem._MEMORY["c"] = [_other("好")]
    result = mem.merge_ocr_messages("c", [_other("好"), _other("好")])
    assert len(result["added"]) == 1
    assert [m["content"] for m in mem._MEMORY["c"]] == ["好", "好"]


def test_new_messages_receive_stable_ids(mem):
    mem.add_message("c", "other", "你好")
    mem.add_message("c", "self", "在")
    ids = [m["id"] for m in mem._MEMORY["c"]]
    assert all(ids)
    assert len(set(ids)) == 2


def test_merged_ocr_messages_receive_ids(mem):
    mem._MEMORY["c"] = [_other("A")]
    mem.merge_ocr_messages("c", [_other("A"), _other("B")])
    assert mem._MEMORY["c"][-1]["content"] == "B"
    assert mem._MEMORY["c"][-1].get("id")


def test_bot_self_message_not_duplicated(mem):
    mem._MEMORY["c"] = [_self("行，回家就躺")]
    result = mem.merge_ocr_messages("c", [_self("行，回家就躺")])
    assert result["added"] == []
    assert len(mem._MEMORY["c"]) == 1


def test_mark_replied_updates_new_and_matched(mem):
    mem._MEMORY["c"] = [_other("A")]
    result = mem.merge_ocr_messages(
        "c", [_other("A"), _other("B")], mark_replied=True)
    assert result["added"][0]["replied"] is True
    assert mem._MEMORY["c"][0]["replied"] is True
    assert mem._MEMORY["c"][1]["replied"] is True


def test_format_transcript_keeps_order_and_maps_unreadable(mem):
    text = mem.format_transcript([
        _other("A", ts="2026-12-09T15:00:00"),
        _self("B", ts="2026-12-09T15:01:00"),
        _other("[无法识别]", ts="2026-12-09T15:02:00"),
    ])
    assert text.index("A") < text.index("B")
    assert "无法识别" in text
    assert "对方:" in text
    assert "【我的回复】B" in text