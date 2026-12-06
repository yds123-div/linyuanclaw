# -*- coding: utf-8 -*-
"""
知识库检索模块

不引入向量库：用中文 1/2/3-gram + 标题加权做词面检索。
- 查询文本：最近几轮对话（对方 + 自己）
- 返回：Top-K 章节块，正文合计不超过预算
- 只依赖标准库，检索失败绝不阻断回复
"""
import logging
import math
import re
from typing import Dict, List, Optional

from ai.knowledge_base import load_chunks

logger = logging.getLogger("knowledge")

_CJK_RE = re.compile(r"[一-鿿]+")
_LATIN_RE = re.compile(r"[a-z0-9]+")

_REFERENCE_HEADER = (
    "【你的知识库参考】\n"
    "以下是从你的话术资料中检索到的相关章节，使用规则：\n"
    "1. 资料里的对话示例中，属于己方角色（如「型男：」「我：」）的内容才是你要说的话。\n"
    "2. 如果某句原话术与当前情境高度吻合，优先直接使用，只替换称呼、微调语气。\n"
    "3. 没有完全合适的，参考其思路和语气，结合当前聊天内容自然改写。\n"
    "4. 与当前话题无关就忽略，不要硬套，也不要向对方提起“资料/书/知识库”。\n"
    "5. 带【敏感】标记的章节只在对方已经进入该情境时使用，绝不主动打压或索要钱财。\n"
    "6. 回复仍然要简短、像真人微信聊天，并遵守所有其他身份与风格规则。\n"
)

_FALLBACK_HEADER = (
    "【你的知识库】以下是你的参考资料，"
    "只在对方问到相关话题时参考，不要主动提及：\n"
)


def _terms(text: str) -> Dict[str, float]:
    """把文本转成中文 1/2/3-gram + 英文/数字词的词频表。

    单字权重较低，用来兜住「哭」「约」这类只有一个核心字的短消息。
    """
    terms: Dict[str, float] = {}
    text = (text or "").lower()
    for run in _CJK_RE.findall(text):
        for ch in run:
            terms[ch] = terms.get(ch, 0.0) + 0.3
        for n in (2, 3):
            for i in range(len(run) - n + 1):
                gram = run[i:i + n]
                terms[gram] = terms.get(gram, 0.0) + 1.0
    for word in _LATIN_RE.findall(text):
        if len(word) >= 2:
            terms[word] = terms.get(word, 0.0) + 1.0
    return terms


def _build_idf(term_sets: List[Dict[str, float]]) -> Dict[str, float]:
    total = len(term_sets)
    df: Dict[str, int] = {}
    for terms in term_sets:
        for term in terms:
            df[term] = df.get(term, 0) + 1
    return {term: math.log((total + 1) / (count + 1)) + 1.0 for term, count in df.items()}


def _vector(terms: Dict[str, float], idf: Dict[str, float]) -> Dict[str, float]:
    return {term: count * idf[term] for term, count in terms.items() if term in idf}


def _cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(value * b.get(term, 0.0) for term, value in a.items())
    if dot <= 0:
        return 0.0
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def build_query(messages: Optional[List[dict]], max_messages: int = 6) -> str:
    """用最近几轮对话构造检索查询，最近一条对方消息加权。"""
    if not messages:
        return ""
    parts: List[str] = []
    last_other = ""
    for msg in messages[-max_messages:]:
        content = str(msg.get("content") or msg.get("text") or "").strip()
        if not content:
            continue
        parts.append(content)
        if msg.get("role") != "self":
            last_other = content
    if last_other:
        # 重复一次，让最近一条对方消息在词频里占更高权重
        parts.append(last_other)
    return "\n".join(parts)


def retrieve(query: str, filenames: Optional[List[str]] = None,
             top_k: int = 3, max_chars: int = 3600) -> List[dict]:
    """检索与 query 最相关的章节块。"""
    query = (query or "").strip()
    if not query:
        return []

    if not filenames:
        from ai.knowledge_base import list_files
        filenames = [f.get("filename", "") for f in list_files() if f.get("filename")]
    if not filenames:
        return []

    chunks = load_chunks(filenames)
    if not chunks:
        return []

    query_terms = _terms(query)
    if not query_terms:
        return []

    body_terms = [_terms(chunk.get("text", "")) for chunk in chunks]
    title_terms = [_terms(" ".join(chunk.get("path") or [chunk.get("title", "")])) for chunk in chunks]

    # IDF 在正文与标题的并集上计算，保证两边使用同一权重空间
    idf = _build_idf([{**body, **title} for body, title in zip(body_terms, title_terms)])
    query_vec = _vector(query_terms, idf)

    scored = []
    for chunk, body, title in zip(chunks, body_terms, title_terms):
        body_score = _cosine(query_vec, _vector(body, idf))
        title_score = _cosine(query_vec, _vector(title, idf))
        score = body_score + 5.0 * title_score
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)

    # 只保留与第一名同一量级的块，避免一条明确命中还硬塞两条无关内容
    min_keep = scored[0][0] * 0.2 if scored else 0.0

    selected: List[dict] = []
    total_chars = 0
    for score, chunk in scored[:top_k]:
        if score < min_keep:
            break
        text = chunk.get("text", "")
        if not text:
            continue
        remaining = max_chars - total_chars
        if remaining <= 0:
            break
        if len(text) > remaining:
            if remaining < 200:
                break
            text = text[:remaining] + "\n...（已截断）"
        selected.append({
            "id": chunk.get("id", ""),
            "file": chunk.get("file", ""),
            "path": list(chunk.get("path") or []),
            "title": chunk.get("title", ""),
            "text": text,
            "score": round(score, 4),
            "sensitive": list(chunk.get("sensitive") or []),
        })
        total_chars += len(text)

    return selected


def format_reference(chunks: List[dict]) -> str:
    """把检索结果格式化成 prompt 片段。"""
    if not chunks:
        return ""
    parts = [_REFERENCE_HEADER]
    for chunk in chunks:
        path = " / ".join(chunk.get("path") or [chunk.get("title", "")])
        sensitive = chunk.get("sensitive") or []
        tag = f"【敏感：{'、'.join(sensitive)}】" if sensitive else ""
        parts.append(f"--- {path} {tag}---\n{chunk.get('text', '')}")
    return "\n\n".join(parts).strip()


def retrieve_for_mode(messages: Optional[List[dict]], is_group: bool = False,
                      filenames: Optional[List[str]] = None,
                      top_k: int = 3, max_chars: int = 3600) -> str:
    """模式绑定知识库的检索入口：群聊、未绑定文件时直接返回空。"""
    if is_group or not filenames:
        return ""
    query = build_query(messages)
    chunks = retrieve(query, filenames, top_k=top_k, max_chars=max_chars)
    if not chunks:
        logger.info("知识库检索无命中: %s", (query or "")[:80])
        return ""
    titles = " | ".join(" / ".join(c.get("path") or [c.get("title", "")]) for c in chunks)
    logger.info("知识库命中 %d 块 [%s]", len(chunks), titles)
    return format_reference(chunks)


def fallback_content(filenames: Optional[List[str]], max_chars: int = 4000) -> str:
    """索引/检索异常时的全文回退。"""
    if not filenames:
        return ""
    from ai.knowledge_base import get_content_for_files
    text = get_content_for_files(filenames)
    if not text:
        return ""
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n...（知识库内容过长，已截断）"
    return _FALLBACK_HEADER + text