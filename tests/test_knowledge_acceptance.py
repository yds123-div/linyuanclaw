# -*- coding: utf-8 -*-
"""真实话术库验收测试。

本地 `data/knowledge_base/型男撩妹套路话术.docx` 不存在时自动跳过（文件不入库）。
"""
import os

import pytest

from ai import knowledge_base as kb
from ai.knowledge_retrieval import retrieve, retrieve_for_mode

DOC = "型男撩妹套路话术.docx"

pytestmark = pytest.mark.skipif(
    not os.path.exists(os.path.join(kb._KB_DIR, DOC)),
    reason="本地话术库未安装",
)


@pytest.fixture(scope="module")
def index():
    result = kb.build_index(DOC, force=True)
    assert result, "话术库索引构建失败"
    return result


def _hits(query):
    return retrieve(query, [DOC], top_k=3, max_chars=3600)


def _joined(results):
    return "\n".join(" / ".join(r.get("path") or []) + "\n" + r.get("text", "") for r in results)


def test_index_is_clean(index):
    assert len(index["chunks"]) > 80
    assert all(c["path"] for c in index["chunks"])
    # 目录区已跳过：第一个章节是正文 H1，而不是「正文」或带点线的目录行
    assert index["chunks"][0]["path"][0] == "本书籍使用方法"
    assert not any("...." in c["text"] for c in index["chunks"])


@pytest.mark.parametrize("query,expected", [
    ("你在干嘛呢", "女生问你在干嘛"),
    ("今天我迟到了", "女生迟到"),
    ("给你看个丑照", "丑照惯例"),
    ("怎么约她出来", "怎么约出来"),
    ("异地的怎么聊", "异地的妹子怎么聊"),
    ("她闺蜜总是捣乱", "如何应对闺蜜"),
    ("在上班吗", "在上班吗"),
    ("见面前怎么调情", "见面前调情"),
    ("我哭了", "女生发哭"),
])
def test_expected_section_in_top3(index, query, expected):
    results = _hits(query)
    assert expected in _joined(results)


def test_red_packet_query_hits_money_sensitive_section(index):
    results = _hits("她问我要红包")
    assert results
    assert any(r.get("sensitive") for r in results)


def test_group_chat_returns_nothing(index):
    text = retrieve_for_mode(
        [{"role": "other", "content": "你在干嘛呢"}],
        is_group=True,
        filenames=[DOC],
    )
    assert text == ""


def test_unrelated_message_is_handled(index):
    # 不做硬性阈值：只要不崩溃、不超过预算即可；是否采用交给 prompt 规则
    results = _hits("今天天气不错")
    assert len(results) <= 3
    assert sum(len(r["text"]) for r in results) <= 3800