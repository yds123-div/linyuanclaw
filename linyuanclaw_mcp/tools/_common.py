# -*- coding: utf-8 -*-
"""MCP 工具共用的 JSON 返回与后端调用。"""

from __future__ import annotations

import json
from typing import Any

from ..backend import Backend, BackendError, BackendUnavailable, redact


def ok(**payload: Any) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False)


def err(code: str, message: str, **extra: Any) -> str:
    return json.dumps(
        {"ok": False, "error": code, "message": message, **extra},
        ensure_ascii=False,
    )


def backend_call(
    backend: Backend,
    method: str,
    path: str,
    body: Any = None,
    *,
    redact_response: bool = False,
    timeout: float | None = None,
) -> str:
    try:
        data = backend.request(method.upper(), path, json=body, timeout=timeout)
    except BackendUnavailable as exc:
        return err("backend_unavailable", str(exc))
    except BackendError as exc:
        return err(
            "backend_error",
            f"backend returned {exc.status}",
            status=exc.status,
            detail=exc.detail,
        )
    if redact_response:
        data = redact(data)
    if isinstance(data, dict) and "ok" in data:
        return json.dumps(data, ensure_ascii=False)
    return json.dumps({"ok": True, "data": data}, ensure_ascii=False)