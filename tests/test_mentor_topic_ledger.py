# -*- coding: utf-8 -*-
"""话题账本：分类、话题提取、连续轮数与提示词生成测试。"""
from ai import mentor_topic_ledger as ledger


def _use_tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(ledger, "_state_path", lambda: tmp_path / "mentor_topic_state.json")


def test_classify_categories():
    assert ledger.classify_category("你躺床上刷到啥了？") == "her"
    assert ledger.classify_category("我刚关电脑，准备洗漱。") == "me"
    assert ledger.classify_category("我们都躺床上刷手机。") == "us"
    assert ledger.classify_category("今天下雨了。") == "other"


def test_extract_topic():
    assert ledger.extract_topic("准备去洗漱。") == "洗漱"
    assert ledger.extract_topic("点个夜宵补补脑子。") == "夜宵"
    assert ledger.extract_topic("今天下雨了。") == "天气"
    assert ledger.extract_topic("被你抓包了。") == ""


def test_same_topic_hits_three_turn_cap(monkeypatch, tmp_path):
    _use_tmp_state(monkeypatch, tmp_path)
    ledger.record_reply("咸鱼", "嗯，我也刚忙完，准备洗漱。")
    ledger.record_reply("咸鱼", "没刷啊，我刚关电脑，准备去洗漱。")
    ledger.record_reply("咸鱼", "我去洗漱，等会也躺平。")

    hint = ledger.build_hint("咸鱼")
    assert "上一类：我，已连续 3 条" in hint
    assert "当前话题：洗漱，已连续 3 条" in hint
    assert "禁止再提“洗漱”" in hint
    assert "本轮必须换话题" in hint


def test_topic_cap_counts_across_a_tangent(monkeypatch, tmp_path):
    _use_tmp_state(monkeypatch, tmp_path)
    ledger.record_reply("咸鱼", "嗯，我也刚忙完，准备洗漱。")
    ledger.record_reply("咸鱼", "感觉你在刷短视频。")
    ledger.record_reply("咸鱼", "没刷啊，我刚关电脑，准备去洗漱。")
    ledger.record_reply("咸鱼", "我去洗漱，等会也躺平。")

    hint = ledger.build_hint("咸鱼")
    assert "上一类：我，已连续 2 条" in hint
    assert "当前话题：洗漱，已连续 3 条" in hint
    assert "禁止再提“洗漱”" in hint


def test_category_change_resets_category_turns(monkeypatch, tmp_path):
    _use_tmp_state(monkeypatch, tmp_path)
    ledger.record_reply("咸鱼", "我去洗漱，等会也躺平。")
    ledger.record_reply("咸鱼", "你躺床上刷到啥了？")

    state = ledger._load_all()["咸鱼"]
    assert state["last_category"] == "her"
    assert state["category_turns"] == 1


def test_empty_hint_when_no_state(monkeypatch, tmp_path):
    _use_tmp_state(monkeypatch, tmp_path)
    hint = ledger.build_hint("陌生人")
    assert "暂无记录" in hint
    assert "她→我→我们→其他" in hint


def test_restart_persists_state(monkeypatch, tmp_path):
    _use_tmp_state(monkeypatch, tmp_path)
    ledger.record_reply("咸鱼", "我去洗漱，等会也躺平。")
    hint = ledger.build_hint("咸鱼")
    assert "当前话题：洗漱，已连续 1 条" in hint