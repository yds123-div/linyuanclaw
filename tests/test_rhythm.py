# -*- coding: utf-8 -*-
"""代码化节奏统计测试。"""
from ai.rhythm import analyze_rhythm, build_rhythm_directive


def _self(text):
    return {"role": "self", "content": text}


def _other(text):
    return {"role": "other", "content": text}


def test_counts_consecutive_questions():
    messages = [
        _self("今天忙吗"),
        _other("还行"),
        _self("吃的什么"),
        _other("随便"),
        _self("那你周末有空吗"),
    ]
    result = analyze_rhythm(messages)
    assert result["consecutive_questions"] == 3


def test_statement_breaks_question_streak():
    messages = [
        _self("今天忙吗"),
        _self("我这边刚忙完"),
        _self("你周末有空吗"),
    ]
    result = analyze_rhythm(messages)
    assert result["consecutive_questions"] == 1


def test_detects_repeated_topic_from_shared_bigrams():
    messages = [
        _self("火锅店排队太久了"),
        _self("那家火锅店味道还行"),
        _self("下次换一家火锅店吧"),
    ]
    result = analyze_rhythm(messages)
    assert result["topic_streak"] == 3
    assert "火锅" in "".join(result["topic_keywords"])


def test_directive_contains_computed_counts():
    text = build_rhythm_directive(
        {"consecutive_questions": 3, "topic_streak": 3, "topic_keywords": ["火锅"]})
    assert "连续提问 3 条" in text
    assert "同一话题连续 3 条" in text
    assert "火锅" in text
    assert "不要自行重数" in text