# -*- coding: utf-8 -*-
"""外部编排端点（MCP 客户端按需驱动）。

设计要点：
- 不新增后台循环；客户端领取租约后逐步调用 scan/open/read/send。
- 租约过期自动失效；无租约时所有编排端点返回 409。
- 发送统一走 api.manual_send，与手机端共用发送锁。
"""

from __future__ import annotations

import base64
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse

import core.globals as G
from api.manual_send import ManualSendError, send_manual_reply

_DEFAULT_LEASE_SECONDS = 120
_MAX_LEASE_SECONDS = 3600
_lease_lock = threading.Lock()
_lease_expires_at = 0.0


# ==================== 会话租约 ====================


def _lease_active() -> bool:
    with _lease_lock:
        return _lease_expires_at > time.time()


def is_external_active() -> bool:
    """供 /api/start 检查：外部会话活跃时不允许启动自动回复。"""
    return _lease_active()


def _lease_remaining() -> float:
    with _lease_lock:
        return max(0.0, _lease_expires_at - time.time())


def _require_lease() -> None:
    if not _lease_active():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "external_session_required",
                "message": "先调用 /api/ext/session/start 领取编排租约",
            },
        )


@contextmanager
def _allow_rpa_clicks():
    """外部编排期间临时放行 RPA 点击。

    自动回复未运行时，executor._stop_check 会返回 True 并拒绝所有点击；
    open-next / disengage 需要一次性的点击放行。
    """
    executor = getattr(G, "rpa_executor", None)
    old_stop = getattr(executor, "_stop_check", None) if executor else None
    if executor:
        executor._stop_check = lambda: False
    try:
        yield
    finally:
        if executor:
            executor._stop_check = old_stop


def _stop_auto_reply() -> None:
    """等价于 POST /api/stop，但可安全地在任意状态调用。"""
    G.is_running = False
    with G.processing_lock:
        G.processing = False
    monitor = getattr(G, "monitor", None)
    if monitor:
        try:
            monitor.stop()
            if monitor.is_paused():
                monitor.resume()
        except Exception:
            pass
    limiter = getattr(G, "rate_limiter", None)
    if limiter:
        try:
            limiter.unlock_messages()
        except Exception:
            pass
    executor = getattr(G, "rpa_executor", None)
    if executor:
        try:
            executor.kill_helper()
        except Exception:
            pass
    helper = getattr(G, "window_helper", None)
    if helper:
        try:
            helper.clear_active_hwnd()
        except Exception:
            pass


def _current_unread() -> dict[str, Any]:
    return {
        "key": getattr(G, "current_unread_key", ""),
        "contact": getattr(G, "current_unread_contact", ""),
        "row_y": getattr(G, "current_unread_row_y", 0),
        "identity": getattr(G, "current_unread_identity", ""),
    }


def _focus_hwnd(hwnd: int) -> int:
    """把外部编排指定的窗口设为 active 并置前。"""
    helper = getattr(G, "window_helper", None)
    if not hwnd or not helper:
        return 0
    try:
        helper.set_active_hwnd(hwnd)
        helper.bring_to_front(hwnd)
    except Exception:
        return 0
    return hwnd


def _lease_seconds(body: dict[str, Any], key: str = "lease_seconds") -> int:
    try:
        value = int(body.get(key) or _DEFAULT_LEASE_SECONDS)
    except (TypeError, ValueError):
        value = _DEFAULT_LEASE_SECONDS
    return max(30, min(value, _MAX_LEASE_SECONDS))


# ==================== 路由 ====================


def register_ext_routes(app) -> None:
    @app.post("/api/ext/session/start")
    def ext_session_start(body: dict | None = None):
        global _lease_expires_at

        body = body or {}
        stop_auto = bool(body.get("stop_auto_reply", True))
        seconds = _lease_seconds(body)

        stopped = False
        if G.is_running:
            if not stop_auto:
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "error": "auto_reply_running",
                        "message": "自动回复正在运行；传 stop_auto_reply=true 或先调用 /api/stop",
                    },
                )
            _stop_auto_reply()
            stopped = True

        with _lease_lock:
            _lease_expires_at = time.time() + seconds
            expires_at = _lease_expires_at

        return {
            "ok": True,
            "external_active": True,
            "lease_expires_at": expires_at,
            "stopped_auto_reply": stopped,
        }

    @app.post("/api/ext/session/heartbeat")
    def ext_session_heartbeat(body: dict | None = None):
        global _lease_expires_at

        body = body or {}
        seconds = _lease_seconds(body)
        with _lease_lock:
            if _lease_expires_at <= time.time():
                raise HTTPException(409, detail={"error": "external_session_expired"})
            _lease_expires_at = time.time() + seconds
            expires_at = _lease_expires_at
        return {"ok": True, "lease_expires_at": expires_at}

    @app.post("/api/ext/session/end")
    def ext_session_end(body: dict | None = None):
        global _lease_expires_at

        with _lease_lock:
            _lease_expires_at = 0.0
        return {"ok": True, "external_active": False}

    @app.get("/api/ext/state")
    def ext_state():
        helper = getattr(G, "window_helper", None)
        windows: list[Any] = []
        active_hwnd = 0
        if helper:
            try:
                windows = helper.find_all_im_windows()
            except Exception:
                windows = []
            try:
                active_hwnd = helper.get_active_hwnd()
            except Exception:
                active_hwnd = 0
        return {
            "ok": True,
            "running": bool(G.is_running),
            "processing": bool(G.processing),
            "external_active": _lease_active(),
            "lease_expires_at": time.time() + _lease_remaining() if _lease_active() else 0,
            "current_unread": _current_unread(),
            "active_hwnd": active_hwnd,
            "windows": windows,
        }

    # ==================== 观察 ====================

    @app.post("/api/ext/scan")
    def ext_scan(body: dict | None = None):
        _require_lease()
        body = body or {}
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0
        _focus_hwnd(hwnd)
        from detection.unread_poller import UnreadPoller

        poller = UnreadPoller(interval_ms=10000)
        with _allow_rpa_clicks():
            result = poller.scan_once(allow_when_stopped=True, trigger=False)

        error = str(result.get("error") or "")
        if error in {"components-not-ready", "target-window-not-found", "no-contact-list-rect"}:
            return JSONResponse(
                status_code=503,
                content={"ok": False, "error": error, "result": result},
            )

        has_unread = bool(result.get("dots") or result.get("nav_badge"))
        return {"ok": True, "has_unread": has_unread, "result": result}

    @app.post("/api/ext/open-next")
    def ext_open_next(body: dict | None = None):
        _require_lease()
        if not getattr(G, "window_helper", None):
            return JSONResponse(
                status_code=503, content={"ok": False, "error": "window_helper_unavailable"}
            )
        body = body or {}
        try:
            requested_hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            requested_hwnd = 0
        _focus_hwnd(requested_hwnd)
        from core.chat_recognizer import _open_first_unread_chat

        with _allow_rpa_clicks():
            opened = bool(_open_first_unread_chat())
        helper = getattr(G, "window_helper", None)
        hwnd = 0
        if helper:
            try:
                hwnd = helper.get_active_hwnd()
            except Exception:
                hwnd = 0
        return {
            "ok": True,
            "opened": opened,
            "current_unread": _current_unread(),
            "hwnd": hwnd,
        }

    @app.post("/api/ext/read-current")
    def ext_read_current(body: dict | None = None):
        _require_lease()
        body = body or {}
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0
        _focus_hwnd(hwnd)
        from config_manager import get_config
        from core.chat_recognizer import _recognize_current_chat

        result = _recognize_current_chat(get_config())
        if not result:
            return JSONResponse(
                status_code=502, content={"ok": False, "error": "recognition_failed"}
            )

        helper = getattr(G, "window_helper", None)
        effective_hwnd = hwnd
        if not effective_hwnd and helper:
            try:
                effective_hwnd = int(helper.get_active_hwnd() or 0)
            except Exception:
                effective_hwnd = 0

        contact_name = str(result.get("contact_name") or "")
        G.last_read_contact = contact_name
        G.last_read_hwnd = effective_hwnd
        G.last_read_at = time.time()

        payload: dict[str, Any] = {
            "ok": True,
            "contact_name": contact_name,
            "is_group": bool(result.get("is_group")),
            "group_member_count": int(result.get("group_member_count") or 0),
            "has_message": bool(result.get("has_message")),
            "messages": result.get("messages") or [],
            "hwnd": effective_hwnd,
        }

        if body.get("include_screenshot"):
            mode = str(body.get("screenshot_mode") or "base64").strip().lower()
            try:
                import cv2
                from ai.vision_analyzer import capture_chat_image

                img = capture_chat_image(G.window_helper, prefer_background=True)
                if img is not None:
                    ok, buf = cv2.imencode(".png", img)
                    if ok:
                        if mode == "path":
                            path = Path(tempfile.gettempdir()) / "linyuanclaw_chat.png"
                            path.write_bytes(buf.tobytes())
                            payload["screenshot_path"] = str(path)
                        else:
                            payload["screenshot_b64"] = base64.b64encode(
                                buf.tobytes()
                            ).decode("ascii")
            except Exception as exc:
                payload["screenshot_error"] = str(exc)

        return payload

    # ==================== 上下文与评审 ====================

    @app.post("/api/ext/context")
    def ext_context(body: dict | None = None):
        _require_lease()
        body = body or {}

        contact = str(body.get("contact") or "").strip()
        is_group = bool(body.get("is_group"))
        try:
            max_messages = int(body.get("max_messages") or 50)
        except (TypeError, ValueError):
            max_messages = 50

        from ai.context_builder import build_reply_context

        ctx = build_reply_context(
            contact or None, is_group=is_group, max_messages=max_messages
        )
        messages = ctx.get("messages") or []

        state: dict[str, Any] = {}
        if contact:
            try:
                from ai.contact_state import get_state

                state = get_state(contact) or {}
            except Exception:
                state = {}

        rhythm_analysis: dict[str, Any] = {}
        rhythm_directive = ""
        try:
            from ai.rhythm import analyze_rhythm, build_rhythm_directive

            rhythm_analysis = analyze_rhythm(messages) or {}
            rhythm_directive = build_rhythm_directive(rhythm_analysis)
        except Exception:
            pass

        knowledge = ""
        knowledge_files: list[str] = []
        if body.get("include_knowledge", True) and not is_group:
            try:
                from ai.chat_modes import get_active_knowledge_files
                from ai.knowledge_retrieval import retrieve_for_mode

                knowledge_files = get_active_knowledge_files()
                knowledge = retrieve_for_mode(
                    messages, is_group=is_group, filenames=knowledge_files
                )
            except Exception as exc:
                knowledge = ""
                knowledge_files = []
                if getattr(G, "logger", None):
                    G.logger.warning("外部编排知识库检索失败: %s", exc)

        return {
            "ok": True,
            "contact": contact,
            "is_group": is_group,
            "transcript": ctx.get("transcript", ""),
            "latest_other": ctx.get("latest_other", ""),
            "messages": messages,
            "dropped": ctx.get("dropped", 0),
            "state": state,
            "rhythm": {"analysis": rhythm_analysis, "directive": rhythm_directive},
            "knowledge": knowledge,
            "knowledge_files": knowledge_files,
        }

    @app.post("/api/ext/review")
    def ext_review(body: dict | None = None):
        _require_lease()
        body = body or {}

        reply = str(body.get("reply") or "")
        if not reply.strip():
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "reply_required"}
            )

        contact = str(body.get("contact") or "").strip()
        is_group = bool(body.get("is_group"))
        messages = body.get("messages")
        if messages is None and contact:
            try:
                from ai.chat_memory import get_messages_for_contact

                messages = get_messages_for_contact(
                    contact, limit=20, is_group=is_group
                )
            except Exception:
                messages = []
        messages = messages or []

        latest_other = str(body.get("latest_other") or "")
        if not latest_other:
            for item in reversed(messages):
                if item.get("role") == "other":
                    latest_other = str(item.get("text") or "")
                    break

        recent_self = [
            str(item.get("text") or "")
            for item in messages
            if item.get("role") == "self"
        ][-5:]

        state: dict[str, Any] = {}
        if contact:
            try:
                from ai.contact_state import get_state

                state = get_state(contact) or {}
            except Exception:
                state = {}

        from ai.reply_guard import check_reply
        from ai.reply_quality import analyze_reply

        guard = check_reply(reply, state, latest_other, recent_self)
        quality = analyze_reply(reply, None, messages)

        return {
            "ok": True,
            "passed": bool(guard.get("ok")),
            "guard": guard,
            "quality": quality,
        }

    # ==================== 发送与收尾 ====================

    @app.post("/api/ext/send")
    def ext_send(body: dict | None = None):
        _require_lease()
        body = body or {}
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0
        try:
            return send_manual_reply(
                str(body.get("text") or ""),
                contact=str(body.get("contact") or "").strip(),
                is_group=bool(body.get("is_group")),
                force=bool(body.get("force")),
                hwnd=hwnd,
                reason=str(body.get("reason") or ""),
                request_id=str(body.get("request_id") or ""),
                enforce_policy=True,
            )
        except ManualSendError as exc:
            return JSONResponse(status_code=exc.status, content=exc.payload)

    @app.post("/api/ext/disengage")
    def ext_disengage(body: dict | None = None):
        _require_lease()
        from config_manager import get_config
        from core.chat_replier import _disengage_web, _is_web_config

        config = get_config()
        if _is_web_config(config):
            with _allow_rpa_clicks():
                _disengage_web(config)
            return {"ok": True, "disengaged": True}
        return {"ok": True, "disengaged": False, "reason": "not_web_platform"}

    @app.post("/api/ext/cooldown")
    def ext_cooldown(body: dict | None = None):
        _require_lease()
        body = body or {}

        key = str(body.get("key") or getattr(G, "current_unread_key", "") or "")
        identity = str(
            body.get("identity") or getattr(G, "current_unread_identity", "") or ""
        )
        if not key and not identity:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "key_or_identity_required"},
            )
        try:
            minutes = max(1, int(body.get("minutes") or 10))
        except (TypeError, ValueError):
            minutes = 10

        from core.conversation_cooldown import get_cooldown

        cooldown = get_cooldown()
        if key:
            cooldown.force_cooldown(key, minutes * 60)
        if identity:
            cooldown.force_cooldown(identity, minutes * 60)

        return {
            "ok": True,
            "key": key,
            "identity": identity,
            "minutes": minutes,
        }