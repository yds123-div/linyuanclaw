# -*- coding: utf-8 -*-
"""联系人状态账本的合并与 prompt 渲染测试（不调用模型）。"""
import pytest

from ai import contact_state as cs


@pytest.fixture()
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_STATE_FILE", tmp_path / "contact_states.json")
    monkeypatch.setattr(cs, "_STATES", {})
    monkeypatch.setattr(cs, "_LOADED", True)
    return cs


def test_merge_facts_explicit_overrides_inferred(state):
    old = {"facts": [{"key": "city", "value": "上海", "confidence": "inferred"}]}
    incoming = {"facts": [{"key": "city", "value": "杭州", "confidence": "explicit",
                           "source": "我老家杭州的"}]}
    merged = state._merge_state("c", old, incoming)
    city = next(x for x in merged["facts"] if x["key"] == "city")
    assert city["value"] == "杭州"
    assert city["confidence"] == "explicit"


def test_merge_facts_inferred_does_not_override_explicit(state):
    old = {"facts": [{"key": "city", "value": "杭州", "confidence": "explicit"}]}
    incoming = {"facts": [{"key": "city", "value": "上海", "confidence": "inferred"}]}
    merged = state._merge_state("c", old, incoming)
    city = next(x for x in merged["facts"] if x["key"] == "city")
    assert city["value"] == "杭州"


def test_newer_explicit_overrides_older_explicit_and_keeps_previous(state):
    old = {"facts": [{"key": "city", "value": "杭州", "confidence": "explicit",
                      "updated_at": "2026-12-01T10:00:00"}]}
    incoming = {"facts": [{"key": "city", "value": "上海", "confidence": "explicit",
                           "source": "我搬到上海了"}]}
    merged = state._merge_state("c", old, incoming)
    city = next(x for x in merged["facts"] if x["key"] == "city")
    assert city["value"] == "上海"
    assert city["updated_at"]
    assert city["previous"][0]["value"] == "杭州"


def test_same_fact_keeps_first_updated_at(state):
    old = {"facts": [{"key": "city", "value": "杭州", "confidence": "inferred",
                      "updated_at": "2026-12-01T10:00:00"}]}
    incoming = {"facts": [{"key": "city", "value": "杭州", "confidence": "explicit"}]}
    merged = state._merge_state("c", old, incoming)
    city = next(x for x in merged["facts"] if x["key"] == "city")
    assert city["confidence"] == "explicit"
    assert city["updated_at"] == "2026-12-01T10:00:00"


def test_maybe_update_state_records_covers_until(state, monkeypatch):
    import ai.chat_memory as cm
    monkeypatch.setattr(
        cm, "get_messages_for_contact",
        lambda contact, limit=30, is_group=False: [
            {"id": "m1", "role": "other", "content": "a"},
            {"id": "m2", "role": "other", "content": "b"},
        ],
    )
    monkeypatch.setattr(cm, "format_transcript",
                        lambda messages, is_group=False: "对方: a\n对方: b")
    monkeypatch.setattr(
        state, "_extract_state_with_llm",
        lambda *args, **kwargs: {
            "facts": [{"key": "city", "value": "上海", "confidence": "inferred"}],
        },
    )
    merged = state.maybe_update_state("c", api_key="k", force=True)
    assert merged["covers_until_msg_id"] == "m2"


def test_merge_state_keeps_open_loops_and_boundaries(state):
    old = {"open_loops": [{"type": "question", "text": "你哪里的", "status": "open"}]}
    incoming = {
        "open_loops": [
            {"type": "question", "text": "你哪里的", "status": "resolved"},
            {"type": "invitation", "text": "一起做饭", "status": "declined"},
        ],
        "boundaries": ["短期不能去上海", "不想出门"],
        "commitments": ["等你好了再约"],
        "stage": {"met": False, "last_invite": "一起做饭", "last_invite_response": "那个..."},
        "summary": "刚认识，她感冒了，对做饭邀约迟疑。",
    }
    merged = state._merge_state("c", old, incoming)
    loops = {x["text"]: x["status"] for x in merged["open_loops"]}
    assert loops["你哪里的"] == "resolved"
    assert loops["一起做饭"] == "declined"
    assert merged["boundaries"] == ["短期不能去上海", "不想出门"]
    assert merged["commitments"] == ["等你好了再约"]
    assert merged["stage"]["met"] is False
    assert "感冒" in merged["summary"]


def test_build_state_prompt_contains_facts_and_rules(state):
    state.save_state("c", {
        "facts": [{"key": "city", "value": "上海", "confidence": "inferred"},
                  {"key": "health", "value": "感冒中", "confidence": "explicit"}],
        "self_claims": [{"key": "occupation", "value": "互联网运营"}],
        "stage": {"met": False, "first_contact": "2026-12-08"},
        "open_loops": [{"type": "question", "text": "你哪个地方的", "status": "open"}],
        "boundaries": ["短期不能去上海"],
        "commitments": ["等你好了再约"],
        "topics": {"冷": 6, "火锅": 4},
        "summary": "刚认识一天，她感冒了。",
    })
    prompt = state.build_state_prompt("c")
    assert "长期记忆" in prompt
    assert "上海" in prompt and "推断" in prompt
    assert "感冒中" in prompt and "明确" in prompt
    assert "尚未线下见面" in prompt
    assert "你哪个地方的" in prompt
    assert "短期不能去上海" in prompt
    assert "不要编造" in prompt
    assert "不要提来家里/一起做饭/被窝" in prompt


def test_build_state_prompt_empty_when_missing(state):
    assert state.build_state_prompt("nobody") == ""