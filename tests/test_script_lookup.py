# -*- coding: utf-8 -*-
"""恋爱话术库参考模块的协议与注入测试。"""
import base64
import json

from ai import script_lookup


# 2026-12 从真实登录请求抓取的参数（签名已用服务端实际请求校验）
LOGIN_PARAMS = {
    "account": "yangdongsheng",
    "password": "yang123456",
    "platform": "windows",
    "notstr2": 0,
    "vt": 1796527544000,
    "gender": "male",
    "vn": "ycwzQRFDEoByy7Sm",
    "client": "h5",
    "ster": 1,
    "frontdomain": "https%3A%2F%2Fliaotian.hanghang.wang%2Fapi",
    "accid": "5",
}
EXPECTED_SIGN = "8e11d572da97967757963791826b9cde"


def _encode_payload(payload) -> str:
    raw = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    key = script_lookup.DECRYPT_KEY.encode("utf-8")
    mixed = bytes(byte ^ key[i % len(key)] for i, byte in enumerate(raw))
    return base64.b64encode(mixed).decode("ascii")


def test_sign_matches_captured_request():
    assert script_lookup.sign_params(dict(LOGIN_PARAMS)) == EXPECTED_SIGN


def test_decode_payload_roundtrip():
    payload = {"userinfo": {"token": "demo-token", "vipmember": 1}, "note": "睡不着"}
    assert script_lookup.decode_payload(_encode_payload(payload)) == payload


def test_extract_replies_filters_and_dedupes():
    items = [
        {"content": [{"key": 2, "value": "睡不着"}, {"key": 1, "value": "A"}, {"key": 1, "value": "A"}]},
        {"content": [{"key": 1, "value": "B"}, {"key": 1, "value": ""}]},
    ]
    assert script_lookup._extract_replies(items, 3) == ["A", "B"]


def test_extract_replies_drops_english_for_chinese_query():
    items = [
        {"content": [{"key": 1, "value": "I'm fine thank you"}]},
        {"content": [{"key": 1, "value": "我很好，刚好在想你"}]},
    ]
    assert script_lookup._extract_replies(items, 5, query="你好吗") == ["我很好，刚好在想你"]


def test_reference_requires_picking_a_candidate():
    text = script_lookup.format_reference("在干嘛呢", ["想你了", "在等你呀"])
    assert "候选回复" in text
    assert "必须从上述候选中选择一条" in text
    assert "1. 想你了" in text
    assert "2. 在等你呀" in text


def test_recent_other_messages_stops_at_self_and_dedupes():
    messages = [
        {"role": "other", "content": "旧消息"},
        {"role": "self", "content": "回复"},
        {"role": "other", "content": "在干嘛"},
        {"role": "other", "content": "在干嘛"},
        {"role": "other", "content": "吃了吗"},
    ]
    assert script_lookup._recent_other_messages(messages) == ["在干嘛", "吃了吗"]


def test_recent_other_messages_skips_voice_and_filler():
    messages = [
        {"role": "self", "content": "上一句"},
        {"role": "other", "content": "[语音: 2s]"},
        {"role": "other", "content": "哈哈哈"},
        {"role": "other", "content": "你喜欢吃烤鱼吗"},
        {"role": "other", "content": "[语音: 2s]"},
    ]
    assert script_lookup._recent_other_messages(messages) == ["你喜欢吃烤鱼吗"]


def test_build_reference_covers_multiple_messages(monkeypatch):
    settings = {
        "enabled": True, "account": "u", "password": "p", "apply_group": False,
        "max_results": 5, "timeout": 5, "cache_ttl": 300,
    }
    table = {"问题": ["答案候选"], "吃了吗": ["吃过了，你呢"]}
    monkeypatch.setattr(
        script_lookup, "lookup_reply_scripts",
        lambda query, **kwargs: table.get(query, []),
    )
    messages = [
        {"role": "self", "content": "上一句"},
        {"role": "other", "content": "问题"},
        {"role": "other", "content": "吃了吗"},
    ]
    text = script_lookup.build_reference_text(messages, settings=settings)
    assert "对方连续发了以下几条消息" in text
    assert "1. 问题" in text and "2. 吃了吗" in text
    assert "【对方说：吃了吗】" in text
    assert "不要只答最新一条" in text
    assert "必须从对应候选中选择一条" in text


def test_build_reference_disabled_returns_empty():
    settings = {"enabled": False, "account": "u", "password": "p"}
    messages = [{"role": "other", "content": "睡不着"}]
    assert script_lookup.build_reference_text(messages, settings=settings) == ""


def test_build_reference_uses_latest_other_message(monkeypatch):
    settings = {"enabled": True, "account": "u", "password": "p", "apply_group": False}
    calls = {}

    def fake_lookup(query, **kwargs):
        calls["query"] = query
        return ["不要慌，我唱催眠曲给你听"]

    monkeypatch.setattr(script_lookup, "lookup_reply_scripts", fake_lookup)
    text = script_lookup.build_reference_text(
        [{"role": "self", "content": "在吗"}, {"role": "other", "content": "睡不着"}],
        settings=settings,
    )
    assert calls["query"] == "睡不着"
    assert "对方说：睡不着" in text
    assert "不要慌" in text


def test_group_is_skipped_by_default(monkeypatch):
    settings = {"enabled": True, "account": "u", "password": "p", "apply_group": False}
    monkeypatch.setattr(script_lookup, "lookup_reply_scripts", lambda *args, **kwargs: ["X"])
    messages = [{"role": "other", "content": "睡不着"}]
    assert script_lookup.build_reference_text(messages, is_group=True, settings=settings) == ""


def test_lookup_fails_open_on_network_error(monkeypatch):
    settings = {"enabled": True, "account": "u", "password": "p"}
    monkeypatch.setattr(script_lookup, "_get_session", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    assert script_lookup.lookup_reply_scripts("睡不着", settings=settings) == []