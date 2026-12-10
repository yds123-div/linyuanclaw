# -*- coding: utf-8 -*-
"""发送前阶段门禁与候选过滤测试。"""
from ai import reply_guard as rg


def _state(**kw):
    state = {
        "stage": {"met": False, "last_invite": "一起吃饭", "last_invite_response": "那个..."},
        "facts": [{"key": "health", "value": "感冒中", "confidence": "explicit"}],
        "boundaries": ["短期不能去上海"],
    }
    state.update(kw)
    return state


def test_private_space_blocked_before_meeting():
    result = rg.check_reply("等你好了，咱们一起做饭吃？", _state(), "旧感冒还没好")
    assert result["ok"] is False
    assert "private_space_before_meeting" in result["reasons"]


def test_private_space_allowed_after_meeting():
    state = _state(stage={"met": True})
    result = rg.check_reply("等我周末给你做顿饭", state, "好呀")
    assert result["ok"] is True


def test_invite_after_soft_refusal_blocked():
    state = _state(boundaries=[], facts=[])
    result = rg.check_reply("那周末出来玩吧", state, "那个...")
    assert result["ok"] is False
    assert "invite_after_soft_refusal" in result["reasons"]


def test_invite_while_sick_blocked():
    state = _state(boundaries=[], facts=[{"key": "health", "value": "感冒中"}])
    result = rg.check_reply("周末一起去吃火锅吧", state, "旧感冒还没好")
    assert result["ok"] is False
    assert "invite_while_sick" in result["reasons"]


def test_care_reply_allowed_when_sick():
    result = rg.check_reply("那你先好好养着，别只吃泡面", _state(), "旧感冒还没好")
    assert result["ok"] is True


def test_candidate_filter_drops_cooking_invite():
    kept, dropped = rg.filter_candidates(
        [{"lines": ["什么时候咱们一起做饭吃？", "开门，我来送外卖了"]}],
        _state(),
        "没课不太想出去吃了，点外卖又不太划算",
    )
    assert kept == []
    assert dropped and "private_space_before_meeting" in dropped[0]["gate_dropped"]


def test_candidate_filter_keeps_neutral_line():
    kept, dropped = rg.filter_candidates(
        [{"lines": ["那你先好好养着"]}],
        _state(),
        "旧感冒还没好",
    )
    assert len(kept) == 1 and not dropped


def test_detect_ai_suspicion():
    assert rg.detect_ai_suspicion("你是人工智能吗")
    assert rg.detect_ai_suspicion("你是不是机器人")
    assert rg.detect_ai_suspicion("你用 AI 吗")
    assert not rg.detect_ai_suspicion("你做什么工作的呀")


def test_stage_warning_mentions_private_space_and_illness():
    warning = rg.stage_warning_for_prompt(_state(), "旧感冒还没好")
    assert "没有线下见过面" in warning
    assert "生病" in warning
    assert "不要提" in warning


def test_latest_question_with_generic_ack_blocked():
    result = rg.check_reply("嗯", _state(boundaries=[], facts=[]), "你做什么工作的呀")
    assert result["ok"] is False
    assert "latest_question_unanswered" in result["reasons"]


def test_latest_question_with_answer_allowed():
    result = rg.check_reply("做互联网运营", _state(boundaries=[], facts=[]), "你做什么工作的呀")
    assert result["ok"] is True


def test_repeat_self_blocked():
    result = rg.check_reply(
        "被窝最舒服了，我这也冷得不行",
        _state(boundaries=[], facts=[]),
        "好",
        recent_self=["被窝最舒服了，我这也冷得不行"],
    )
    assert result["ok"] is False
    assert "repeat_self" in result["reasons"]


def test_repeat_self_different_allowed():
    result = rg.check_reply(
        "那你先喝点热水",
        _state(boundaries=[], facts=[]),
        "好",
        recent_self=["被窝最舒服了，我这也冷得不行"],
    )
    assert result["ok"] is True

def test_fact_conflict_city_detected():
    state = {"facts": [{"key": "city", "value": "上海", "confidence": "explicit"}]}
    assert "fact_conflict_city" in rg.detect_fact_conflict("我住在杭州", state)
    assert rg.detect_fact_conflict("我住在上海", state) == []


def test_fact_conflict_age_detected():
    state = {"facts": [{"key": "age", "value": "25岁", "confidence": "explicit"}]}
    assert "fact_conflict_age" in rg.detect_fact_conflict("我今年24岁", state)
    assert rg.detect_fact_conflict("我25岁", state) == []


def test_fact_conflict_ignores_inferred():
    state = {"facts": [{"key": "city", "value": "上海", "confidence": "inferred"}]}
    assert rg.detect_fact_conflict("我住在杭州", state) == []


def test_self_claim_denied_detected():
    state = {"self_claims": [{"key": "pet", "value": "养猫"}]}
    assert "fact_self_claim_denied" in rg.detect_fact_conflict("我没养猫", state)
    assert rg.detect_fact_conflict("我养猫的", state) == []
