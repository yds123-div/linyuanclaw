# -*- coding: utf-8 -*-
"""统一上下文构造的截断与覆盖范围测试。"""
from ai import context_builder as cb


def _msg(role, content, ts, msg_id):
    return {"id": msg_id, "role": role, "content": content, "timestamp": ts}


def _messages():
    return [
        _msg("other", "A" * 20, "2026-12-09T15:00:00", "m1"),
        _msg("self", "B" * 20, "2026-12-09T15:01:00", "m2"),
        _msg("other", "C" * 20, "2026-12-09T15:02:00", "m3"),
        _msg("self", "D" * 20, "2026-12-09T15:03:00", "m4"),
        _msg("other", "E" * 20, "2026-12-09T15:04:00", "m5"),
        _msg("self", "F" * 20, "2026-12-09T15:05:00", "m6"),
        _msg("other", "G" * 20, "2026-12-09T15:06:00", "m7"),
        _msg("self", "H" * 20, "2026-12-09T15:07:00", "m8"),
    ]


def test_build_context_keeps_order_and_coverage():
    result = cb.build_reply_context("c", messages=_messages(), char_budget=0)
    assert result["dropped"] == 0
    assert result["covers_until_msg_id"] == "m8"
    assert result["covers_until_ts"] == "2026-12-09T15:07:00"
    assert result["latest_other"] == "G" * 20
    assert result["context_text"].startswith("【以下是与该联系人的历史聊天记录")
    assert result["transcript"].index("A" * 20) < result["transcript"].index("H" * 20)


def test_budget_trims_oldest_but_keeps_recent():
    result = cb.build_reply_context(
        "c", messages=_messages(), char_budget=200, )
    assert result["dropped"] > 0
    assert len(result["messages"]) >= 6
    assert result["messages"][-1]["id"] == "m8"
    assert result["messages"][0]["id"] != "m1"


def test_no_budget_keeps_everything():
    result = cb.build_reply_context("c", messages=_messages(), char_budget=0)
    assert len(result["messages"]) == 8