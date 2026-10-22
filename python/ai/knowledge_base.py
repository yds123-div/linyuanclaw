# -*- coding: utf-8 -*-
"""
知识库模块
- 支持上传 PDF、DOCX、TXT、MD、JSON 文件
- 自动提取文本内容并存储
- AI 回复时检索相关知识注入 prompt
"""
import json
import logging
import os
import time
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger("knowledge")

# 知识库存储目录
_KB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "knowledge_base")
_MAX_FILES = 100
_MAX_TOTAL_BYTES = 500 * 1024 * 1024  # 500MB
_KB_META = os.path.join(_KB_DIR, "meta.json")

# get_all_content 缓存：避免每次回复都重新读磁盘
_content_cache = ""
_content_cache_files = []  # 上次缓存时的文件指纹（文件名+硬盘mtime）


def _ensure_kb_dir():
    """确保知识库目录存在"""
    os.makedirs(_KB_DIR, exist_ok=True)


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


def _extract_text_from_file(filepath: str) -> str:
    """从文件中提取文本内容"""
    ext = os.path.splitext(filepath)[1].lower()

    try:
        if ext == ".txt" or ext == ".md":
            with open(filepath, "r", encoding="utf-8") as f:
                return f.read()

        elif ext == ".json":
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
                # 如果是字典或列表，提取文本内容
                if isinstance(data, dict):
                    texts = []
                    for k, v in data.items():
                        if isinstance(v, str):
                            texts.append(f"{k}: {v}")
                    return "\n".join(texts)
                elif isinstance(data, list):
                    texts = []
                    for item in data:
                        if isinstance(item, str):
                            texts.append(item)
                        elif isinstance(item, dict):
                            for k, v in item.items():
                                if isinstance(v, str):
                                    texts.append(f"{k}: {v}")
                    return "\n".join(texts)
                return str(data)

        elif ext == ".pdf":
            try:
                import PyPDF2
                text_parts = []
                with open(filepath, "rb") as f:
                    reader = PyPDF2.PdfReader(f)
                    for page in reader.pages:
                        page_text = page.extract_text()
                        if page_text:
                            text_parts.append(page_text)
                return "\n".join(text_parts)
            except ImportError:
                logger.warning("PyPDF2 未安装，无法解析 PDF 文件")
                return ""
            except Exception as e:
                logger.error("PDF 解析失败: %s", e)
                return ""

        elif ext == ".docx":
            try:
                from docx import Document
                doc = Document(filepath)
                text_parts = []
                for para in doc.paragraphs:
                    if para.text.strip():
                        text_parts.append(para.text)
                # 也提取表格内容
                for table in doc.tables:
                    for row in table.rows:
                        row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                        if row_text:
                            text_parts.append(row_text)
                return "\n".join(text_parts)
            except ImportError:
                logger.warning("python-docx 未安装，无法解析 DOCX 文件")
                return ""
            except Exception as e:
                logger.error("DOCX 解析失败: %s", e)
                return ""

        elif ext == ".csv":
            import csv
            text_parts = []
            with open(filepath, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                for row in reader:
                    text_parts.append(" | ".join(row))
            return "\n".join(text_parts)

        else:
            logger.warning("不支持的文件格式: %s", ext)
            return ""
    except UnicodeDecodeError:
        # 尝试其他编码
        try:
            with open(filepath, "r", encoding="gbk") as f:
                return f.read()
        except Exception:
            logger.error("文件编码无法识别: %s", filepath)
            return ""
    except Exception as e:
        logger.error("提取文本失败: %s", e)
        return ""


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
        return {"ok": False, "error": f"无法从文件中提取文本内容（不支持的格式或空文件）"}

    # 计算信息
    file_size = len(file_content)
    char_count = len(text)

    # 保存到元数据
    meta = _load_meta()
    file_info = {
        "filename": final_name,
        "original_name": filename,
        "size": file_size,
        "char_count": char_count,
        "upload_time": time.strftime("%Y-%m-%d %H:%M"),
        "content_preview": text[:200].strip() + ("..." if len(text) > 200 else ""),
    }
    meta["files"].append(file_info)
    _save_meta(meta)

    logger.info("知识库文件已上传: %s (文本长度: %d)", final_name, char_count)
    # 清空缓存，下次 get_all_content 会重新读取
    _content_cache = ""
    _content_cache_files = []
    return {"ok": True, "file": file_info}


def list_files() -> list:
    """获取所有知识库文件列表"""
    meta = _load_meta()
    return meta.get("files", [])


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

    # 更新元数据
    meta = _load_meta()
    meta["files"] = [f for f in meta["files"] if f.get("filename") != filename]
    _save_meta(meta)

    logger.info("知识库文件已删除: %s", filename)
    # 清空缓存，下次 get_all_content 会重新读取
    _content_cache = ""
    _content_cache_files = []
    return {"ok": True}


def get_all_content() -> str:
    """
    获取知识库全部文本内容（用于注入 AI prompt）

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
