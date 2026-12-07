# -*- coding: utf-8 -*-
"""Lin渊Claw - 链路追踪 API（列表 / 详情 / 重放 / 导出 / 清空）。"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime

from fastapi.responses import JSONResponse, Response

from core import trace_store

logger = logging.getLogger("trace")


def _replay_messages(payload: dict) -> list | None:
    """从链路 payload 重建可重放的 messages；视觉统一模式不保存截图，返回 None。"""
    llm = payload.get("llm") if isinstance(payload.get("llm"), dict) else {}
    if (llm.get("mode") or "") == "unified":
        return None
    prompts = payload.get("prompts") if isinstance(payload.get("prompts"), dict) else {}
    system = prompts.get("system") or []
    user = prompts.get("user") or ""
    if not system or not user:
        return None
    messages = [{"role": "system", "content": str(s)} for s in system]
    messages.append({"role": "user", "content": str(user)})
    return messages


def _call_chat(messages: list, model: str, temperature, max_tokens,
               api_key: str, base_url: str) -> str:
    from ai.reply_generator import _ssl_ctx
    body = {
        "model": model,
        "messages": messages,
        "temperature": temperature if temperature is not None else 0.7,
    }
    if max_tokens:
        body["max_tokens"] = max_tokens
    req = urllib.request.Request(
        base_url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    return data["choices"][0]["message"]["content"].strip()


def _markdown(trace: dict, compact: bool = False) -> str:
    payload = trace.get("payload") or {}
    lines = [
        f"# 链路 {trace.get('id')}",
        "",
        f"- 时间: {trace.get('started_at')} → {trace.get('finished_at') or '-'}",
        f"- 联系人: {trace.get('contact') or '-'}",
        f"- 平台: {trace.get('platform') or '-'}",
        f"- 模式: {trace.get('mode') or '-'}",
        f"- 结果: {trace.get('outcome')}（{(trace.get('reason') or '-')}）",
        f"- 耗时: {trace.get('latency_ms')} ms",
        f"- 模型: {trace.get('model') or '-'}（temperature={trace.get('temperature')}）",
        f"- token: prompt={trace.get('prompt_tokens')} completion={trace.get('completion_tokens')}",
        f"- prompt_hash: {trace.get('prompt_hash') or '-'}",
        "",
        "## 最终回复",
        "",
        "```text",
        str(trace.get("final_reply") or "-"),
        "```",
        "",
    ]
    recognition = payload.get("recognition") or {}
    if recognition:
        lines += ["## 识别", "", "```json",
                  json.dumps(recognition, ensure_ascii=False, indent=2), "```", ""]
    steps = payload.get("steps") or []
    if steps and not compact:
        lines += ["## 时间线", ""]
        for s in steps:
            lines.append(f"- `{s.get('at_ms')}ms` **{s.get('name')}**")
            data = s.get("data") or {}
            if data:
                lines.append("```json")
                lines.append(json.dumps(data, ensure_ascii=False, indent=2))
                lines.append("```")
        lines.append("")
    if not compact:
        prompts = payload.get("prompts") or {}
        if prompts:
            lines += ["## 提示词", ""]
            for i, block in enumerate(prompts.get("system") or []):
                lines += [f"### system[{i}]", "", "```text", str(block), "```", ""]
            lines += ["### user", "", "```text", str(prompts.get("user") or ""), "```", ""]
        if payload.get("raw_output"):
            lines += ["## 模型原始输出", "", "```text",
                      str(payload.get("raw_output")), "```", ""]
        if payload.get("send"):
            lines += ["## 发送", "", "```json",
                      json.dumps(payload.get("send"), ensure_ascii=False, indent=2), "```", ""]
    replays = trace.get("replays") or []
    if replays:
        lines += ["## 重放", ""]
        for i, r in enumerate(replays, 1):
            lines += [f"### 重放 {i}（{r.get('at')}）", "", "```text",
                      str(r.get("reply") or r.get("error") or ""), "```", ""]
    return "\n".join(lines)


def register_trace_routes(app):
    """注册链路 API。"""

    @app.get("/api/traces")
    async def api_list_traces(contact: str = "", outcome: str = "", start: str = "",
                              end: str = "", q: str = "", page: int = 1,
                              page_size: int = 50):
        return trace_store.query_traces(
            contact=contact, outcome=outcome, start=start, end=end,
            q=q, page=page, page_size=page_size,
        )

    @app.get("/api/traces/filters")
    async def api_trace_filters():
        return trace_store.get_filters()

    @app.post("/api/traces/clear")
    async def api_clear_traces():
        trace_store.clear_all()
        trace_store.flush()
        return {"ok": True}

    @app.get("/api/traces/{trace_id}")
    async def api_get_trace(trace_id: str):
        trace = trace_store.get_trace(trace_id)
        if not trace:
            return JSONResponse(status_code=404, content={"detail": "not found"})
        payload = trace.get("payload") or {}
        trace["replayable"] = _replay_messages(payload) is not None
        return trace

    @app.post("/api/traces/{trace_id}/replay")
    async def api_replay_trace(trace_id: str, body: dict | None = None):
        trace = trace_store.get_trace(trace_id)
        if not trace:
            return JSONResponse(status_code=404, content={"detail": "not found"})
        payload = trace.get("payload") or {}
        messages = _replay_messages(payload)
        if messages is None:
            return JSONResponse(status_code=400, content={
                "detail": "该回合是视觉统一模式或缺少提示词，暂不支持重放（未保存截图）"})

        from config_manager import get_config
        from core.app_helpers import get_active_model_config
        c = get_config()
        api_key, current_model, base_url = get_active_model_config(c, "chat")
        if not api_key:
            return JSONResponse(status_code=400, content={"detail": "当前未配置聊天 API Key"})

        llm = payload.get("llm") or {}
        use_current_model = bool((body or {}).get("use_current_model"))
        model = current_model if use_current_model else (llm.get("model") or current_model)
        temperature = None if use_current_model else llm.get("temperature")
        max_tokens = None if use_current_model else llm.get("max_tokens")

        record = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "model": model,
            "temperature": temperature,
            "prompt_hash": trace.get("prompt_hash"),
        }
        try:
            record["reply"] = _call_chat(messages, model, temperature, max_tokens,
                                         api_key, base_url)
        except Exception as e:
            logger.warning("链路重放失败 %s: %s", trace_id, e)
            record["error"] = str(e)
            trace_store.append_replay(trace_id, record)
            trace_store.flush()
            return {"ok": False, "error": str(e), "replay": record}
        trace_store.append_replay(trace_id, record)
        trace_store.flush()
        return {"ok": True, "replay": record}

    @app.get("/api/traces/{trace_id}/export")
    async def api_export_trace(trace_id: str, format: str = "json", compact: bool = False):
        trace = trace_store.get_trace(trace_id)
        if not trace:
            return JSONResponse(status_code=404, content={"detail": "not found"})
        if format == "md":
            text = _markdown(trace, compact=compact)
            return Response(
                content=text,
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="trace-{trace_id}.md"'},
            )
        return JSONResponse(
            content=trace,
            headers={"Content-Disposition": f'attachment; filename="trace-{trace_id}.json"'},
        )