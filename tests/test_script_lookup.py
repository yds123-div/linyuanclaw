# -*- coding: utf-8 -*-
"""恋爱话术库参考模块的协议与注入测试。"""
import base64
import json

from ai import script_lookup


# 占位参数，仅用于签名算法的回归测试（不包含真实账号）
LOGIN_PARAMS = {
    "account": "demo-account",
    "password": "demo-password",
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
EXPECTED_SIGN = "377a6dd5ccdbb1a0bad1ab0aa6fec006"


def _encode_payload(payload) -> str:
    raw = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    key = script_lookup.DECRYPT_KEY.encode("utf-8")
    mixed = bytes(byte ^ key[i % len(key)] for i, byte in enumerate(raw))
    return base64.b64encode(mixed).decode("ascii")


def test_sign_matches_known_vector():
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


def test_extract_items_keeps_multi_bubble_together():
    items = [
        {"content": [{"key": 2, "value": "。。。。"},
                     {"key": 1, "value": "怎么回事，你是在吹泡泡吗？"},
                     {"key": 1, "value": "咕噜咕噜咕噜，你这是在水里玩吗？"}]},
        {"content": [{"key": 1, "value": "你是专门研究标点符号的吗"}]},
    ]
    assert script_lookup._extract_items(items, 6) == [
        ["怎么回事，你是在吹泡泡吗？", "咕噜咕噜咕噜，你这是在水里玩吗？"],
        ["你是专门研究标点符号的吗"],
    ]


def test_extract_items_caps_groups_not_lines():
    items = [
        {"content": [{"key": 1, "value": "A1"}, {"key": 1, "value": "A2"}]},
        {"content": [{"key": 1, "value": "B1"}, {"key": 1, "value": "B2"}]},
        {"content": [{"key": 1, "value": "C1"}]},
    ]
    groups = script_lookup._extract_items(items, 2)
    assert groups == [["A1", "A2"], ["B1", "B2"]]


def test_parse_choice():
    assert script_lookup._parse_choice("3", 6) == 3
    assert script_lookup._parse_choice("编号：5", 6) == 5
    assert script_lookup._parse_choice("9", 6) == -1
    assert script_lookup._parse_choice("", 6) == -1


def test_fetch_candidates_keeps_grouped_items(monkeypatch):
    settings = {
        "enabled": True, "account": "u", "password": "p", "apply_group": False,
        "max_results": 6, "timeout": 5, "cache_ttl": 300,
        "mentor_enabled": False,
    }
    monkeypatch.setattr(
        script_lookup, "lookup_reply_items",
        lambda query, **kwargs: [["A1", "A2"], ["B1"]],
    )
    candidates = script_lookup.fetch_candidates(
        [{"role": "other", "content": "你好"}], settings=settings)
    assert [c["lines"] for c in candidates] == [["A1", "A2"], ["B1"]]
    assert candidates[0]["query"] == "你好"


def test_fetch_candidates_includes_mentor_first(monkeypatch):
    settings = {
        "enabled": True, "account": "u", "password": "p", "apply_group": False,
        "max_results": 6, "timeout": 5, "cache_ttl": 300,
        "mentor_enabled": True, "mentor_modus_id": 14,
    }
    monkeypatch.setattr(
        script_lookup, "lookup_reply_items",
        lambda query, **kwargs: [[f"S{i}"] for i in range(6)],
    )
    monkeypatch.setattr(
        script_lookup, "fetch_mentor_reply",
        lambda words, settings=None: "导师给的回复",
    )
    candidates = script_lookup.fetch_candidates(
        [{"role": "other", "content": "你好"}], settings=settings)
    assert len(candidates) == 6
    assert candidates[0]["source"] == "mentor"
    assert candidates[0]["lines"] == ["导师给的回复"]
    assert len([c for c in candidates if c.get("source") != "mentor"]) == 5


def test_choose_candidate_with_single_option_needs_no_model_call():
    candidates = [{"query": "你好", "lines": ["我们好像在哪儿见过"]}]
    assert script_lookup.choose_candidate(candidates, [], "k", "m", "http://x") == 0


def test_parse_scores_valid_json():
    best, scores, sendable = script_lookup._parse_scores(
        '说明文字\n{"scores":[0.3,0.8,0.5,0.7,0.2,0.6],"sendable":[true,true,false,true,false,true],"best":1}\n', 6)
    assert best == 1
    assert scores == [0.3, 0.8, 0.5, 0.7, 0.2, 0.6]
    assert sendable == [True, True, False, True, False, True]


def test_parse_scores_missing_best_uses_highest():
    best, scores, sendable = script_lookup._parse_scores(
        '{"scores":[0.3,0.8,0.5]}', 3)
    assert best == 1
    assert scores == [0.3, 0.8, 0.5]
    assert sendable == [True, True, True]


def test_parse_scores_invalid_returns_negative():
    assert script_lookup._parse_scores('not json', 3) == (-1, [], [])


def test_parse_scores_pads_missing_candidates():
    best, scores, sendable = script_lookup._parse_scores(
        '{"scores":[0.3,0.8],"sendable":[true,true],"best":1}', 3)
    assert scores == [0.3, 0.8, 0.0]
    assert sendable == [True, True, False]
    assert best == 1


def test_marker_penalty_zeroes_out_of_context_candidate():
    candidates = [
        {"query": "嗯", "lines": ["难道这就是月老给我们的缘分吗"]},
        {"query": "嗯", "lines": ["在呢，怎么啦"]},
    ]
    scores = [8, 6]
    sendable = [True, True]
    best = script_lookup._apply_marker_penalty(
        candidates, scores, sendable, [{"role": "other", "content": "嗯"}])
    assert scores[0] == 0
    assert sendable[0] is False
    assert best == 1


def test_parse_validation_yes_no():
    assert script_lookup._parse_validation("YES") is True
    assert script_lookup._parse_validation("No, it doesn't answer.") is False
    assert script_lookup._parse_validation("") is False


def test_repetition_penalty_zeroes_repeated_candidate():
    candidates = [
        {"query": "哈喽", "lines": ["哈喽哈喽"]},
        {"query": "哈喽", "lines": ["在呢，怎么啦"]},
    ]
    scores = [8, 6]
    sendable = [True, True]
    best = script_lookup._apply_repetition_penalty(
        candidates, scores, sendable,
        [{"role": "self", "content": "哈喽哈喽"}, {"role": "other", "content": "哈喽"}])
    assert scores[0] == 0
    assert sendable[0] is False
    assert best == 1


def test_marker_penalty_allows_marker_when_conversation_used_it():
    candidates = [{"query": "月老", "lines": ["月老说我们有缘"]}]
    scores = [8]
    sendable = [True]
    best = script_lookup._apply_marker_penalty(
        candidates, scores, sendable, [{"role": "other", "content": "月老真灵"}])
    assert scores[0] == 8
    assert sendable[0] is True
    assert best == 0


def test_scoring_prompt_contains_rubric_and_json():
    text = script_lookup._format_scoring_prompt(
        [{"query": "嗯", "lines": ["难道这就是月老给我们的缘分吗"]}],
        [{"role": "other", "content": "嗯"}],
    )
    assert "0.00-1.00" in text
    assert "关系阶段" in text
    assert "0.85" in text
    assert '"scores"' in text
    assert '"reason"' in text
    assert '"context"' in text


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


def test_recent_other_messages_skips_images_and_emoji():
    messages = [
        {"role": "other", "content": "[表情包: 咖啡杯]"},
        {"role": "other", "content": "[图片: 女孩坐在床上]"},
        {"role": "other", "content": "好看吗"},
    ]
    assert script_lookup._recent_other_messages(messages) == ["好看吗"]
    assert script_lookup._recent_other_messages(messages[:2]) == []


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