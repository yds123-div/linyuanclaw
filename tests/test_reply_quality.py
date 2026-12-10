# -*- coding: utf-8 -*-
"""回复质量分析：风格与候选采用度。"""
from ai import reply_quality


def test_style_check_ok():
    result = reply_quality.style_check("行，那我先撤了")
    assert result["ok"] is True
    assert result["chars"] <= 20
    assert result["ai_terms"] == []


def test_style_check_flags_long_and_ai_terms():
    result = reply_quality.style_check(
        "其实总的来说，我觉得这件事情我们还是需要再考虑一下的")
    assert result["ok"] is False
    assert "其实" in result["ai_terms"]
    assert "总的来说" in result["ai_terms"]
    assert result["chars"] > 20


def test_adoption_exact():
    candidates = [{"lines": ["刚忙完，刷会儿手机。"]}]
    result = reply_quality.adoption_check("刚忙完刷手机", candidates)
    assert result["adopted"] is True
    assert result["best_index"] == 0


def test_adoption_without_candidates():
    result = reply_quality.adoption_check("你好", [])
    assert result["adopted"] is None


def test_adoption_unrelated():
    result = reply_quality.adoption_check("刚下班到家", [{"lines": ["早点睡吧"]}])
    assert result["adopted"] is False


BANKSIA_HISTORY = [
    {"role": "other", "content": "你好"},
    {"role": "self", "content": "哈哈，你好，这么晚还没睡呀"},
    {"role": "other", "content": "嗯"},
    {"role": "other", "content": "你不也是"},
    {"role": "self", "content": "哈哈被你发现了，失眠还是刷手机？"},
    {"role": "other", "content": "失眠"},
    {"role": "self", "content": "咋啦，想事情睡不着？"},
]


def test_chat_rhythm_three_questions_then_statement():
    result = reply_quality.chat_rhythm(
        BANKSIA_HISTORY, "我也失眠，刚刷到个挺逗的视频")
    assert result["history_question_turns"] == 3
    assert result["reply_is_question"] is False
    assert result["forced_statement"] is True
    assert result["violation"] is None


def test_chat_rhythm_violation():
    result = reply_quality.chat_rhythm(BANKSIA_HISTORY, "你平时也失眠吗？")
    assert result["history_question_turns"] == 3
    assert result["reply_is_question"] is True
    assert result["forced_statement"] is False
    assert result["violation"] == "question_cap_exceeded"


def test_chat_rhythm_two_questions_allowed():
    result = reply_quality.chat_rhythm(
        BANKSIA_HISTORY[:-2], "那你想啥呢？")
    assert result["history_question_turns"] == 2
    assert result["reply_is_question"] is True
    assert result["violation"] is None


THINKER_HISTORY = [
    {"role": "other", "content": "玩手机"},
    {"role": "other", "content": "你多大？"},
    {"role": "self", "content": "23，你呢？"},
    {"role": "other", "content": "19"},
    {"role": "self", "content": "19啊，还在上学？"},
    {"role": "other", "content": "没有"},
    {"role": "self", "content": "那已经上班啦？"},
    {"role": "other", "content": "还没有"},
    {"role": "other", "content": "没找到工作"},
    {"role": "self", "content": "这么晚还在玩手机啊"},
    {"role": "other", "content": "[表情包: 三个笑哭]"},
    {"role": "self", "content": "哈哈，睡不着啊？"},
    {"role": "other", "content": "还不困"},
    {"role": "self", "content": "反正你不困，再聊五毛钱的？"},
]


def test_chat_rhythm_six_questions():
    result = reply_quality.chat_rhythm(
        THINKER_HISTORY, "我也没睡，刚在刷视频")
    assert result["history_question_turns"] == 6
    assert result["reply_is_question"] is False
    assert result["forced_statement"] is True
    assert result["violation"] is None