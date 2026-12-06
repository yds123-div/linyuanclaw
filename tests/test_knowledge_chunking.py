# -*- coding: utf-8 -*-
"""知识库 DOCX 提取/切块/敏感标注测试。"""
import pytest

from ai import knowledge_base as kb


@pytest.fixture()
def kb_env(tmp_path, monkeypatch):
    kb_dir = tmp_path / "knowledge_base"
    kb_dir.mkdir(parents=True, exist_ok=True)
    index_dir = kb_dir / ".index"
    monkeypatch.setattr(kb, "_KB_DIR", str(kb_dir))
    monkeypatch.setattr(kb, "_INDEX_DIR", str(index_dir))
    monkeypatch.setattr(kb, "_KB_META", str(kb_dir / "meta.json"))
    monkeypatch.setattr(kb, "_content_cache", "")
    monkeypatch.setattr(kb, "_content_cache_files", [])
    return kb_dir


def _make_docx(path):
    from docx import Document

    doc = Document()
    # 目录区：应在提取时被跳过
    doc.add_paragraph("目录")
    doc.add_paragraph("第一章 测试................ - 1 -")
    doc.add_paragraph("第 10 展示 -31-")

    doc.add_paragraph("第一章 测试", style="Heading 1")
    doc.add_paragraph("这是第一章的开头说明。")

    doc.add_paragraph("一、开场", style="Heading 2")
    doc.add_paragraph("型男：都加好友了，还不过来打个招呼")
    doc.add_paragraph("女生：哈哈")

    doc.add_paragraph("二、丑照", style="Heading 2")
    doc.add_paragraph("美女：给你看个丑照")
    doc.add_paragraph("型男：人帅，你的")
    doc.add_paragraph("女生要红包时可以用：收了就是我女票")

    doc.add_paragraph("第二章 大章", style="Heading 1")
    for i in range(6):
        doc.add_paragraph(f"第{i}段。" + "型男：这是一段用于测试切块的长文本。" * 20)

    doc.save(str(path))


def test_docx_extraction_skips_toc_and_builds_paths(kb_env):
    _make_docx(kb_env / "demo.docx")
    sections = kb._extract_sections(str(kb_env / "demo.docx"))
    joined = "\n".join(s["text"] for s in sections)

    assert "目录" not in joined
    assert "................" not in joined
    assert "-31-" not in joined

    paths = [tuple(s["path"]) for s in sections]
    assert ("第一章 测试",) in paths
    assert ("第一章 测试", "一、开场") in paths
    assert ("第一章 测试", "二、丑照") in paths


def test_docx_chunks_split_large_chapter(kb_env):
    _make_docx(kb_env / "demo.docx")
    index = kb.build_index("demo.docx", force=True)
    chunks = index["chunks"]

    assert chunks
    assert all(c["char_count"] <= kb._CHUNK_MAX_CHARS for c in chunks)
    large = [c for c in chunks if c["path"] and c["path"][0] == "第二章 大章"]
    assert len(large) >= 2
    assert any("第1段" in c["path"][-1] for c in large)


def test_long_paragraph_without_punctuation_is_hard_split(kb_env):
    (kb_env / "long.md").write_text("# 长文\n## 一节\n" + "甲" * 5000, encoding="utf-8")
    index = kb.build_index("long.md", force=True)
    assert index["chunks"]
    assert all(c["char_count"] <= kb._CHUNK_MAX_CHARS for c in index["chunks"])
    assert len(index["chunks"]) >= 4


def test_docx_without_headings_keeps_body(kb_env):
    from docx import Document

    doc = Document()
    doc.add_paragraph("普通段落一，没有标题样式。")
    doc.add_paragraph("普通段落二，也要保留。")
    doc.save(str(kb_env / "plain.docx"))

    index = kb.build_index("plain.docx", force=True)
    assert index["chunks"]
    joined = "\n".join(c["text"] for c in index["chunks"])
    assert "普通段落一" in joined
    assert "普通段落二" in joined


def test_sensitive_tagging(kb_env):
    _make_docx(kb_env / "demo.docx")
    index = kb.build_index("demo.docx", force=True)
    tagged = [c for c in index["chunks"] if "钱财/投资" in (c.get("sensitive") or [])]
    assert tagged
    assert any("红包" in c["text"] for c in tagged)


def test_index_rebuilds_when_file_changes(kb_env):
    path = kb_env / "demo.md"
    path.write_text("# 标题\n## 第一节\n第一版内容", encoding="utf-8")
    first = kb.build_index("demo.md", force=True)
    assert first["chunks"]

    path.write_text("# 标题\n## 第一节\n第二版内容", encoding="utf-8")
    second = kb.build_index("demo.md")
    assert second["source_mtime"] != first["source_mtime"] or second["source_size"] != first["source_size"]
    assert "第二版" in second["chunks"][0]["text"]


def test_content_for_bound_files(kb_env):
    (kb_env / "a.md").write_text("# A\n## 第一节\n内容 A", encoding="utf-8")
    (kb_env / "b.md").write_text("# B\n## 第一节\n内容 B", encoding="utf-8")
    text = kb.get_content_for_files(["a.md"])
    assert "内容 A" in text
    assert "内容 B" not in text