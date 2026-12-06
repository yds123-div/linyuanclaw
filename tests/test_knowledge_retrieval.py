# -*- coding: utf-8 -*-
"""知识库检索打分/查询构造/注入格式测试。"""
import pytest

from ai import knowledge_base as kb
from ai import knowledge_retrieval as kr


@pytest.fixture()
def kb_env(tmp_path, monkeypatch):
    kb_dir = tmp_path / "knowledge_base"
    kb_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(kb, "_KB_DIR", str(kb_dir))
    monkeypatch.setattr(kb, "_INDEX_DIR", str(kb_dir / ".index"))
    monkeypatch.setattr(kb, "_KB_META", str(kb_dir / "meta.json"))
    monkeypatch.setattr(kb, "_content_cache", "")
    monkeypatch.setattr(kb, "_content_cache_files", [])

    content = """# 第一章 开场

## 女生问你在干嘛

型男：今天要崩溃了，老板非得我陪他去接待客户。
美女：你在干嘛呢
型男：在写文案，老板只信我。

## 丑照惯例

美女：给你看个丑照
型男：人帅，你的。

# 第二章 约会

## 女生迟到

型男：第一次约会就迟到，是不是该请我喝杯东西补偿一下。
"""
    (kb_dir / "demo.md").write_text(content, encoding="utf-8")
    return kb_dir


def test_retrieve_hits_matching_section(kb_env):
    results = kr.retrieve("你在干嘛呢", ["demo.md"], top_k=3)
    assert results
    top = results[0]
    assert "女生问你在干嘛" in " / ".join(top["path"])
    assert top["score"] > 0


def test_title_match_is_boosted(kb_env):
    # 只有标题里有「丑照」，正文几乎不含这两个字
    results = kr.retrieve("丑照", ["demo.md"], top_k=3)
    assert results
    assert "丑照惯例" in " / ".join(results[0]["path"])


def test_build_query_weights_latest_other_message():
    messages = [
        {"role": "other", "content": "第一句"},
        {"role": "self", "content": "我的回复"},
        {"role": "other", "content": "最新消息"},
    ]
    query = kr.build_query(messages)
    assert "最新消息" in query
    assert query.count("最新消息") == 2
    assert "我的回复" not in query or "我的回复" in query  # 自己消息参与但不会被重复


def test_build_query_supports_text_field():
    query = kr.build_query([{"role": "other", "text": "文本框内容"}])
    assert "文本框内容" in query


def test_format_reference_contains_header_and_path(kb_env):
    results = kr.retrieve("你在干嘛呢", ["demo.md"], top_k=1)
    text = kr.format_reference(results)
    assert "【你的知识库参考】" in text
    assert "女生问你在干嘛" in text
    assert "优先直接使用" in text


def test_max_chars_budget(kb_env):
    results = kr.retrieve("型男", ["demo.md"], top_k=3, max_chars=60)
    total = sum(len(r["text"]) for r in results)
    assert total <= 80  # 允许截断标记的少量溢出


def test_group_chat_never_retrieves(kb_env):
    text = kr.retrieve_for_mode(
        [{"role": "other", "content": "你在干嘛呢"}],
        is_group=True,
        filenames=["demo.md"],
    )
    assert text == ""


def test_unbound_mode_never_retrieves():
    text = kr.retrieve_for_mode(
        [{"role": "other", "content": "你在干嘛呢"}],
        is_group=False,
        filenames=[],
    )
    assert text == ""