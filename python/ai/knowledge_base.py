# -*- coding: utf-8 -*-
"""
知识库模块
- 支持上传 PDF、DOCX、TXT、MD、CSV、JSON 文件
- 自动提取文本，并按章节切块建立本地索引
- AI 回复时按当前聊天检索相关章节注入 prompt
"""
import json
import logging
import os
import re
import time
from typing import List, Optional

from config_manager import get_user_data_dir

logger = logging.getLogger("knowledge")

# 知识库存储目录（开发时是项目 data/，打包后是 %APPDATA%/LinYuanClaw/data）
_KB_DIR = str(get_user_data_dir() / "knowledge_base")
_INDEX_DIR = os.path.join(_KB_DIR, ".index")
_MAX_FILES = 100
_MAX_TOTAL_BYTES = 500 * 1024 * 1024  # 500MB
_KB_META = os.path.join(_KB_DIR, "meta.json")

# 切块参数
_CHUNK_MAX_CHARS = 1500
_CHUNK_TARGET_CHARS = 1000

# get_all_content 缓存：避免每次回复都重新读磁盘
_content_cache = ""
_content_cache_files = []  # 上次缓存时的文件指纹（文件名+硬盘mtime）

# 目录行：点线 + 页码、纯页码
_TOC_DOT_RE = re.compile(r"(?:\.{4,}|…{6,}|·{6,})")
_PAGE_ONLY_RE = re.compile(r"^\s*-?\s*\d{1,4}\s*-?\s*$")
_TOC_PAGE_TAIL_RE = re.compile(r"-\s*\d{1,4}\s*-?\s*$")

# 敏感话术分组（只在 prompt 中提示，不从索引中排除）
_SENSITIVE_GROUPS = {
    "打压/贬低": ("打压", "嫌弃", "贬低", "丑拒", "废物"),
    "服从性测试": ("服从性测试", "服从测试", "测试她", "让她证明"),
    "钱财/投资": ("引导投资", "红包", "转账", "索要", "要钱", "买单"),
}


def _ensure_kb_dir():
    """确保知识库目录存在"""
    os.makedirs(_KB_DIR, exist_ok=True)


def _ensure_index_dir():
    os.makedirs(_INDEX_DIR, exist_ok=True)


def _load_meta() -> dict:
    """加载元数据"""
    _ensure_kb_dir()
    if os.path.exists(_KB_META):
        try:
            with open(_KB_META, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("加载知识库元数据失败: %s", e)
    return {"files": []}


def _save_meta(meta: dict):
    """保存元数据"""
    _ensure_kb_dir()
    try:
        with open(_KB_META, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("保存知识库元数据失败: %s", e)


# ==================== 文本提取与切块 ====================

def _clean_text(text: str) -> str:
    """清理文本：去首尾空白、压缩空行、去掉零宽字符。"""
    text = text.replace("﻿", "").replace("​", "")
    lines = []
    for raw in text.splitlines():
        line = raw.replace("\t", " ").strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def _is_toc_line(text: str) -> bool:
    """判断是否是目录行（点线页码 / 纯页码 / “目录”标题）。"""
    if not text:
        return True
    if text.strip() in ("目录", "目  录", "目 录"):
        return True
    if _TOC_DOT_RE.search(text):
        return True
    if _PAGE_ONLY_RE.match(text):
        return True
    if _TOC_PAGE_TAIL_RE.search(text):
        return True
    return False


def _heading_level(para) -> int:
    """识别 Word 标题级别（1/2），兼容中英文样式名。"""
    style = getattr(para, "style", None)
    if style is None:
        return 0
    candidates = []
    for attr in ("style_id", "name"):
        value = getattr(style, attr, "") or ""
        candidates.append(str(value).lower().replace(" ", ""))
    for token in candidates:
        if token.startswith("heading1") or token.startswith("标题1"):
            return 1
        if token.startswith("heading2") or token.startswith("标题2"):
            return 2
    return 0


def _extract_docx_sections(filepath: str) -> List[dict]:
    """按标题层级把 DOCX 拆成章节。"""
    from docx import Document

    doc = Document(filepath)
    sections: List[dict] = []
    current = {"path": ["正文"], "lines": []}
    current_h1 = ""
    started = False

    def flush():
        if current["lines"]:
            text = _clean_text("\n".join(current["lines"]))
            if text:
                sections.append({"path": list(current["path"]), "text": text})

    for para in doc.paragraphs:
        text = re.sub(r"\s{2,}", " ", (para.text or "").replace("\t", " ")).strip()
        if not text or _is_toc_line(text):
            continue
        level = _heading_level(para)
        if level:
            started = True
        elif not started:
            # 跳过第一个标题之前的目录/封面残留
            continue

        if level == 1:
            flush()
            current_h1 = text
            current = {"path": [text], "lines": []}
        elif level == 2:
            flush()
            path = [current_h1, text] if current_h1 else [text]
            current = {"path": path, "lines": []}
        else:
            current["lines"].append(text)
    flush()

    # 没有任何标题样式的普通 DOCX：不丢弃正文，整体作为一章
    if not sections:
        plain_lines = []
        for para in doc.paragraphs:
            text = re.sub(r"\s{2,}", " ", (para.text or "").replace("\t", " ")).strip()
            if text and not _is_toc_line(text):
                plain_lines.append(text)
        if plain_lines:
            sections.append({"path": ["正文"], "text": _clean_text("\n".join(plain_lines))})

    # 表格内容并入最后一个章节
    table_lines = []
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text and not _is_toc_line(row_text):
                table_lines.append(row_text)
    if table_lines:
        if sections:
            sections[-1]["text"] = _clean_text(sections[-1]["text"] + "\n" + "\n".join(table_lines))
        else:
            sections.append({"path": ["表格"], "text": _clean_text("\n".join(table_lines))})

    return sections


def _extract_text_sections(text: str, title: str) -> List[dict]:
    """纯文本类文件：按 Markdown 标题切分（如果有），否则整篇一个章节。"""
    text = _clean_text(text)
    if not text:
        return []

    lines = text.split("\n")
    if any(line.startswith("#") for line in lines):
        sections: List[dict] = []
        path = [title]
        buf: List[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                if buf:
                    sections.append({"path": list(path), "text": _clean_text("\n".join(buf))})
                buf = []
                path = [title, stripped[3:].strip()]
            elif stripped.startswith("# "):
                if buf:
                    sections.append({"path": list(path), "text": _clean_text("\n".join(buf))})
                buf = []
                path = [stripped[2:].strip()]
            else:
                buf.append(line)
        if buf:
            sections.append({"path": list(path), "text": _clean_text("\n".join(buf))})
        return [s for s in sections if s["text"]]

    return [{"path": [title], "text": text}]


def _extract_sections(filepath: str) -> List[dict]:
    """按文件类型提取结构化章节。"""
    ext = os.path.splitext(filepath)[1].lower()
    title = os.path.basename(filepath)

    try:
        if ext == ".docx":
            return _extract_docx_sections(filepath)

        if ext in (".txt", ".md"):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    text = f.read()
            except UnicodeDecodeError:
                with open(filepath, "r", encoding="gbk") as f:
                    text = f.read()
            return _extract_text_sections(text, title)

        if ext == ".pdf":
            import PyPDF2
            text_parts = []
            with open(filepath, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                for page in reader.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text_parts.append(page_text)
            return _extract_text_sections("\n".join(text_parts), title)

        if ext == ".csv":
            import csv
            rows = []
            with open(filepath, "r", encoding="utf-8-sig") as f:
                for row in csv.reader(f):
                    rows.append(" | ".join(row))
            return _extract_text_sections("\n".join(rows), title)

        if ext == ".json":
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            texts = []
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, str):
                        texts.append(f"{k}: {v}")
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, str):
                        texts.append(item)
                    elif isinstance(item, dict):
                        for k, v in item.items():
                            if isinstance(v, str):
                                texts.append(f"{k}: {v}")
            if not texts:
                texts.append(str(data))
            return _extract_text_sections("\n".join(texts), title)

        logger.warning("不支持的文件格式: %s", ext)
        return []
    except ImportError as e:
        logger.warning("解析 %s 缺少依赖: %s", ext, e)
        return []
    except Exception as e:
        logger.error("提取文本失败 %s: %s", filepath, e)
        return []


def _extract_text_from_file(filepath: str) -> str:
    """从文件中提取纯文本（兼容旧接口）。"""
    sections = _extract_sections(filepath)
    return "\n".join(sec["text"] for sec in sections if sec.get("text"))


def _split_by_punct(text: str, size: int) -> List[str]:
    """按句号/问号/感叹号等把超长段落切成约 size 字符的片段。"""
    parts = re.split(r"(?<=[。！？!?；;])", text)
    pieces: List[str] = []
    buf = ""
    for part in parts:
        if not part:
            continue
        if len(buf) + len(part) > size and buf:
            pieces.append(buf)
            buf = part
        else:
            buf += part
    if buf:
        pieces.append(buf)
    return pieces


def _split_text(text: str, target: int) -> List[str]:
    """把长章节按段落切到约 target 字符。"""
    if len(text) <= target:
        return [text]
    pieces: List[str] = []
    buf = ""
    for para in text.split("\n"):
        if len(para) > _CHUNK_MAX_CHARS:
            if buf:
                pieces.append(buf)
                buf = ""
            pieces.extend(_split_by_punct(para, target))
            continue
        if len(buf) + len(para) + 1 > target and buf:
            pieces.append(buf)
            buf = para
        else:
            buf = f"{buf}\n{para}" if buf else para
    if buf:
        pieces.append(buf)

    # 兜底：没有标点、单句超长的段落也硬切到上限以内
    normalized: List[str] = []
    for piece in pieces:
        if len(piece) <= _CHUNK_MAX_CHARS:
            normalized.append(piece)
        else:
            normalized.extend(
                piece[i:i + _CHUNK_MAX_CHARS]
                for i in range(0, len(piece), _CHUNK_MAX_CHARS)
            )
    return [p for p in normalized if p.strip()]


def _sensitive_tags(text: str) -> List[str]:
    """标注敏感话术类别。"""
    tags = []
    for tag, words in _SENSITIVE_GROUPS.items():
        if any(word in text for word in words):
            tags.append(tag)
    return tags


def _chunk_sections(sections: List[dict]) -> List[dict]:
    """把章节切成检索块。"""
    chunks: List[dict] = []
    for sec in sections:
        text = _clean_text(sec.get("text", ""))
        if not text:
            continue
        path = sec.get("path") or ["正文"]
        pieces = _split_text(text, _CHUNK_TARGET_CHARS)
        multi = len(pieces) > 1
        for idx, piece in enumerate(pieces, 1):
            chunk_path = list(path)
            if multi:
                chunk_path.append(f"第{idx}段")
            chunks.append({
                "path": chunk_path,
                "title": chunk_path[-1] if chunk_path else "",
                "text": piece,
                "char_count": len(piece),
                "sensitive": _sensitive_tags(" ".join(chunk_path) + "\n" + piece),
            })
    for i, chunk in enumerate(chunks, 1):
        chunk["id"] = f"ch_{i:04d}"
    return chunks


# ==================== 索引 ====================

def _index_path(filename: str) -> str:
    safe = os.path.basename(filename)
    return os.path.join(_INDEX_DIR, safe + ".index.json")


def build_index(filename: str, force: bool = False) -> Optional[dict]:
    """为单个文件建立/刷新索引，返回索引字典。"""
    _ensure_kb_dir()
    safe = os.path.basename(filename)
    filepath = os.path.join(_KB_DIR, safe)
    if not os.path.exists(filepath):
        return None

    stat = os.stat(filepath)
    idx_path = _index_path(safe)

    if not force and os.path.exists(idx_path):
        try:
            with open(idx_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if (existing.get("source_mtime") == stat.st_mtime
                    and existing.get("source_size") == stat.st_size):
                return existing
        except Exception:
            pass

    sections = _extract_sections(filepath)
    chunks = _chunk_sections(sections)
    index = {
        "file": safe,
        "source_mtime": stat.st_mtime,
        "source_size": stat.st_size,
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "chunks": chunks,
    }

    _ensure_index_dir()
    tmp_path = idx_path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, idx_path)
    except Exception as e:
        logger.error("写入知识库索引失败 %s: %s", safe, e)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass

    logger.info("知识库索引已建立: %s (%d 块)", safe, len(chunks))
    return index


def index_status(filename: str) -> dict:
    """返回文件索引状态，不触发重建。"""
    idx_path = _index_path(filename)
    if not os.path.exists(idx_path):
        return {"indexed": False, "chunk_count": 0}
    try:
        with open(idx_path, "r", encoding="utf-8") as f:
            index = json.load(f)
        return {"indexed": True, "chunk_count": len(index.get("chunks", []))}
    except Exception:
        return {"indexed": False, "chunk_count": 0}


def load_chunks(filenames: List[str]) -> List[dict]:
    """加载指定文件的所有检索块（索引缺失或过期时自动重建）。"""
    chunks: List[dict] = []
    for filename in filenames or []:
        try:
            index = build_index(filename)
            if index:
                for chunk in index.get("chunks", []):
                    chunk = dict(chunk)
                    chunk["file"] = index.get("file", filename)
                    chunks.append(chunk)
        except Exception as e:
            logger.error("加载知识库索引失败 %s: %s", filename, e)
    return chunks


# ==================== 对外接口 ====================

def upload_file(file_content: bytes, filename: str, save_path: Optional[str] = None) -> dict:
    """
    上传文件到知识库

    参数:
        file_content: 文件二进制内容
        filename: 原始文件名
        save_path: 可选，自定义保存路径

    返回:
        {"ok": True, "file": {...}} 或 {"ok": False, "error": "..."}
    """
    _ensure_kb_dir()

    # 检查文件数和总大小限制
    meta = _load_meta()
    existing_files = meta.get("files", [])
    if len(existing_files) >= _MAX_FILES:
        return {"ok": False, "error": f"知识库文件数量已达上限（{_MAX_FILES} 个），请先删除不需要的文件"}
    current_total = sum(f.get("size", 0) for f in existing_files)
    new_file_size = len(file_content)
    if current_total + new_file_size > _MAX_TOTAL_BYTES:
        return {"ok": False, "error": f"知识库总大小已达上限（{_MAX_TOTAL_BYTES // 1024 // 1024}MB），请先删除不需要的文件"}

    # 安全文件名
    safe_name = os.path.basename(filename)
    # 防止同名覆盖
    base, ext = os.path.splitext(safe_name)
    final_path = os.path.join(_KB_DIR, safe_name)
    counter = 1
    while os.path.exists(final_path):
        final_path = os.path.join(_KB_DIR, f"{base}_{counter}{ext}")
        counter += 1

    final_name = os.path.basename(final_path)

    # 保存文件
    try:
        with open(final_path, "wb") as f:
            f.write(file_content)
    except Exception as e:
        logger.error("保存文件失败: %s", e)
        return {"ok": False, "error": f"保存文件失败: {e}"}

    # 提取文本
    text = _extract_text_from_file(final_path)
    if not text:
        os.remove(final_path)
        return {"ok": False, "error": "无法从文件中提取文本内容（不支持的格式或空文件）"}

    # 建立索引（失败不影响上传，检索时会回退全文）
    try:
        build_index(final_name, force=True)
    except Exception as e:
        logger.warning("上传后建立索引失败 %s: %s", final_name, e)

    # 计算信息
    file_size = len(file_content)
    char_count = len(text)
    chunks = []
    try:
        idx = build_index(final_name)
        if idx:
            chunks = idx.get("chunks", [])
    except Exception:
        pass

    # 保存到元数据
    meta = _load_meta()
    file_info = {
        "filename": final_name,
        "original_name": filename,
        "size": file_size,
        "char_count": char_count,
        "chunk_count": len(chunks),
        "upload_time": time.strftime("%Y-%m-%d %H:%M"),
        "content_preview": text[:200].strip() + ("..." if len(text) > 200 else ""),
    }
    meta["files"].append(file_info)
    _save_meta(meta)

    logger.info("知识库文件已上传: %s (文本长度: %d, 切块: %d)", final_name, char_count, len(chunks))
    global _content_cache, _content_cache_files
    _content_cache = ""
    _content_cache_files = []
    return {"ok": True, "file": file_info}


def list_files() -> list:
    """获取所有知识库文件列表（附带索引状态）。"""
    meta = _load_meta()
    files = meta.get("files", [])
    for item in files:
        item.update(index_status(item.get("filename", "")))
    return files


def delete_file(filename: str) -> dict:
    """删除知识库文件"""
    _ensure_kb_dir()
    # 安全处理：只取文件名，防止路径穿越（如 ../../config.json）
    filename = os.path.basename(filename)
    filepath = os.path.join(_KB_DIR, filename)

    if not os.path.exists(filepath):
        return {"ok": False, "error": "文件不存在"}

    try:
        os.remove(filepath)
    except Exception as e:
        return {"ok": False, "error": f"删除文件失败: {e}"}

    # 删除索引
    try:
        idx_path = _index_path(filename)
        if os.path.exists(idx_path):
            os.remove(idx_path)
    except Exception as e:
        logger.warning("删除知识库索引失败 %s: %s", filename, e)

    # 更新元数据
    meta = _load_meta()
    meta["files"] = [f for f in meta["files"] if f.get("filename") != filename]
    _save_meta(meta)

    logger.info("知识库文件已删除: %s", filename)
    global _content_cache, _content_cache_files
    _content_cache = ""
    _content_cache_files = []
    return {"ok": True}


def get_content_for_files(filenames: List[str]) -> str:
    """获取指定文件的全文（用于检索失败时的回退）。"""
    all_text_parts = []
    for filename in filenames or []:
        safe = os.path.basename(filename)
        filepath = os.path.join(_KB_DIR, safe)
        if not os.path.exists(filepath):
            continue
        text = _extract_text_from_file(filepath)
        if text:
            all_text_parts.append(f"--- {safe} ---\n{text}")
    return "\n\n".join(all_text_parts)


def get_all_content() -> str:
    """
    获取知识库全部文本内容（兼容旧接口）

    返回拼接后的文本，如果知识库为空返回空字符串
    使用缓存机制：文件列表或文件内容变化时才重新读取，避免重复磁盘 IO
    """
    global _content_cache, _content_cache_files

    meta = _load_meta()
    files = meta.get("files", [])
    if not files:
        return ""

    # 用文件名 + 硬盘实际修改时间(mtime)作为指纹
    # 不管通过 API 还是手动改文件，只要文件变了指纹就不同，缓存就会失效
    _ensure_kb_dir()
    current_fingerprint = []
    for f in files:
        fn = f.get("filename", "")
        fp = os.path.join(_KB_DIR, fn)
        mtime = os.path.getmtime(fp) if os.path.exists(fp) else -1
        current_fingerprint.append((fn, mtime))

    if current_fingerprint == _content_cache_files and _content_cache:
        return _content_cache

    all_text_parts = []
    for file_info in files:
        filename = file_info.get("filename", "")
        filepath = os.path.join(_KB_DIR, filename)
        if not os.path.exists(filepath):
            continue
        text = _extract_text_from_file(filepath)
        if text:
            all_text_parts.append(f"--- {file_info.get('original_name', filename)} ---\n{text}")

    _content_cache = "\n\n".join(all_text_parts)
    _content_cache_files = current_fingerprint
    return _content_cache


def get_total_chars() -> int:
    """获取知识库总字符数"""
    meta = _load_meta()
    return sum(f.get("char_count", 0) for f in meta.get("files", []))