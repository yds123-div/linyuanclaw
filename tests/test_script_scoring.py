# -*- coding: utf-8 -*-
"""候选评分：解析、加权、过滤报告、阈值筛选。"""
from ai import script_lookup


def test_parse_scored_valid():
    text = (
        '{"scores":['
        '{"index":0,"context":0.9,"intent":0.8,"natural":0.9,"safe":1.0,"reason":"a"},'
        '{"index":1,"context":0.5,"intent":0.5,"natural":0.6,"safe":1.0,"reason":"b"}'
        ']}'
    )
    results, err = script_lookup._parse_scored(text, 2)
    assert err == ""
    expected = round(0.4 * 0.9 + 0.2 * 0.8 + 0.25 * 0.9 + 0.15 * 1.0, 3)
    assert results[0]["total"] == expected
    assert results[1]["total"] < 0.85


def test_parse_scored_missing_candidate():
    text = ('{"scores":['
            '{"index":0,"context":0.9,"intent":0.9,"natural":0.9,"safe":1.0,"reason":"a"}'
            ']}')
    results, err = script_lookup._parse_scored(text, 2)
    assert err == ""
    assert results[1]["total"] == 0
    assert "未返回" in results[1]["reason"]


def test_parse_scored_invalid():
    results, err = script_lookup._parse_scored("not json", 1)
    assert results == []
    assert err


def test_filter_candidates_with_report():
    messages = [
        {"role": "self", "content": "我刚下班"},
        {"role": "other", "content": "在干嘛"},
    ]
    candidates = [
        {"query": "在干嘛", "lines": ["我刚下班"]},
        {"query": "在干嘛", "lines": ["月老给你牵线了"]},
        {"query": "在干嘛", "lines": ["刚忙完"]},
    ]
    kept, dropped = script_lookup.filter_candidates_with_report(candidates, messages)
    assert len(kept) == 1
    assert kept[0]["source_index"] == 2
    assert len(dropped) == 2
    assert "重复" in dropped[0]["reason"]
    assert "凭空" in dropped[1]["reason"]


def test_prepare_candidates_threshold(monkeypatch):
    monkeypatch.setattr(script_lookup, "fetch_candidates", lambda *a, **k: [
        {"query": "在干嘛", "lines": ["刚忙完"]},
        {"query": "在干嘛", "lines": ["在忙"]},
    ])
    monkeypatch.setattr(script_lookup, "score_candidates", lambda *a, **k: {
        "results": [
            {"index": 0, "context": 0.95, "intent": 0.9, "natural": 0.9,
             "safe": 1.0, "total": 0.93, "reason": "ok"},
            {"index": 1, "context": 0.6, "intent": 0.6, "natural": 0.7,
             "safe": 1.0, "total": 0.68, "reason": "弱"},
        ],
        "error": "",
        "elapsed_ms": 1,
    })
    report = script_lookup.prepare_candidates(
        [{"role": "other", "content": "在干嘛"}],
        threshold=0.85,
        settings={"enabled": True, "min_score": 0.85, "score_enabled": True},
    )
    assert len(report["selected"]) == 1
    assert report["selected"][0]["score"] == 0.93
    assert report["selected"][0]["lines"] == ["刚忙完"]
    assert report["reference_hint"]["candidates"][0]["score"] == 0.93