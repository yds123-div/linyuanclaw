# -*- coding: utf-8 -*-
"""手机遥控相关路由

接口分两类：
  - 桌面端（仅本机）：配对信息、设备管理、局域网开关
  - 手机端：状态、会话、配置、启停、窗口、人工代发、立刻检查、截图

非回环请求的白名单在 api/mobile_access.py 的 _MOBILE_ALLOWED 中维护，
中间件会拒绝所有未列入白名单的 /api 请求。
"""
import re
import threading
import time
from datetime import datetime

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from core.app_init import DEFAULT_CONFIG

# 手机端允许读写的配置项（危险项一律不开放）
_MOBILE_CONFIG_KEYS = (
    "system_prompt",
    "reply_rate",
    "hourly_max",
    "daily_max",
    "cooldown_after_reply",
    "night_mode",
    "night_start",
    "night_end",
    "temperature",
    "reply_language",
    "max_chinese_reply_len",
    "max_english_reply_len",
    "enable_group_reply",
    "group_reply_rate",
    "group_reply_mode",
    "group_reply_at_always",
    "banned_words_enabled",
    "enable_memory",
    "recheck_after_reply",
)

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def register_mobile_routes(app):
    from api import mobile_access
    from config_manager import get_config, save_config
    import core.globals as G
    from core.app_helpers import _validate_ai_config
    from core.chat_replier import on_message_detected
    from ai.chat_memory import (
        get_all_contacts, get_contact_messages,
        get_all_groups, get_group_messages,
        add_message, add_group_message,
    )
    from ai.human_transfer import get_transfer_log

    _summary_cache = {"time": 0.0, "data": None}
    _windows_cache = {"time": 0.0, "data": []}
    _state_lock = threading.Lock()
    _send_lock = threading.Lock()

    # ==================== 工具函数 ====================

    def _today():
        return datetime.now().strftime("%Y-%m-%d")

    def _norm_name(value):
        return re.sub(r"\s+", "", str(value or "")).strip().lower()

    def _same_name(a, b):
        na, nb = _norm_name(a), _norm_name(b)
        if not na or not nb:
            return False
        return na == nb or na in nb or nb in na

    def _raw_windows():
        now = time.time()
        with _state_lock:
            if now - _windows_cache["time"] < 3.0 and _windows_cache["data"]:
                return list(_windows_cache["data"])
        try:
            data = G.window_helper.find_all_im_windows()
        except Exception:
            data = []
        with _state_lock:
            _windows_cache["time"] = now
            _windows_cache["data"] = list(data)
        return data

    def _windows():
        data = _raw_windows()
        enabled_hwnds = set(G.window_helper.get_enabled_hwnds())
        all_enabled = not enabled_hwnds
        active = G.window_helper.get_active_hwnd()
        result = []
        for w in data:
            item = dict(w)
            item["enabled"] = all_enabled or item.get("hwnd") in enabled_hwnds
            item["active"] = item.get("hwnd") == active
            result.append(item)
        return result

    def _pick_hwnd(preferred=0):
        if preferred:
            return int(preferred)
        active = G.window_helper.get_active_hwnd()
        if active:
            return int(active)
        for w in _windows():
            if w.get("enabled"):
                return int(w["hwnd"])
        data = _raw_windows()
        return int(data[0]["hwnd"]) if data else 0

    def _summary():
        """聚合今日统计与最近会话（2 秒缓存）。"""
        now = time.time()
        with _state_lock:
            if now - _summary_cache["time"] < 2.0 and _summary_cache["data"] is not None:
                return _summary_cache["data"]

        today = _today()
        c = get_config()
        stats = {
            "date": today,
            "received": 0,
            "replied": 0,
            "self_sent": 0,
            "unreplied": 0,
            "reply_rate": 0,
            "contacts": 0,
            "groups": 0,
        }
        sessions = []

        if c.get("enable_memory", True):
            groups = set(get_all_groups())

            def _collect(name, is_group, messages):
                if not messages:
                    return
                last = messages[-1]
                today_msgs = [m for m in messages
                              if str(m.get("timestamp", "")).startswith(today)]
                today_other = [m for m in today_msgs if m.get("role") == "other"]
                today_self = [m for m in today_msgs if m.get("role") == "self"]
                if is_group:
                    stats["groups"] += 1
                else:
                    stats["contacts"] += 1
                stats["received"] += len(today_other)
                stats["replied"] += sum(1 for m in today_other if m.get("replied"))
                stats["self_sent"] += len(today_self)
                stats["unreplied"] += sum(1 for m in today_other if not m.get("replied"))
                sessions.append({
                    "name": name,
                    "is_group": is_group,
                    "last_message": str(last.get("content", ""))[:80],
                    "last_role": last.get("role", ""),
                    "last_time": last.get("timestamp", ""),
                    "unreplied": sum(1 for m in messages
                                     if m.get("role") == "other" and not m.get("replied")),
                    "message_count": len(messages),
                    "today_received": len(today_other),
                })

            for name in get_all_contacts():
                if name in groups:
                    continue
                _collect(name, False, get_contact_messages(name))
            for name in groups:
                _collect(name, True, get_group_messages(name))

            sessions.sort(key=lambda r: r.get("last_time", ""), reverse=True)

        stats["reply_rate"] = round(
            stats["replied"] / max(stats["received"], 1) * 100, 1
        )
        data = {"today": stats, "sessions": sessions[:30]}
        with _state_lock:
            _summary_cache["time"] = now
            _summary_cache["data"] = data
        return data

    def _public_config():
        c = get_config()
        return {k: c.get(k, DEFAULT_CONFIG.get(k)) for k in _MOBILE_CONFIG_KEYS}

    # ==================== 手机端：配对 / 校验 ====================

    @app.post("/api/mobile/pair")
    async def mobile_pair(body: dict, request: Request):
        code = body.get("code", "")
        device_name = body.get("device_name", "手机")
        client_ip = request.client.host if request.client else ""
        result = mobile_access.pair(code, device_name, client_ip)
        if not result.get("ok"):
            return JSONResponse(status_code=401, content=result)
        if getattr(G, "logger", None):
            G.logger.info("手机配对成功: name=%s ip=%s", result.get("name"), client_ip)
        return result

    @app.get("/api/mobile/ping")
    async def mobile_ping(request: Request):
        device = getattr(request.state, "mobile_device", None)
        return {
            "ok": True,
            "device": device,
            "server_time": datetime.now().isoformat(timespec="seconds"),
        }

    # ==================== 手机端：状态 / 会话 ====================

    @app.get("/api/mobile/state")
    def mobile_state():
        summary = _summary()
        with G.processing_lock:
            processing = G.processing
        return {
            "running": bool(G.is_running),
            "im_running": bool(G.window_helper.is_im_running()),
            "processing": processing,
            "monitor_running": bool(G.monitor.is_running()),
            "ai_ready": _validate_ai_config(get_config()) is None,
            "memory_enabled": bool(get_config().get("enable_memory", True)),
            "windows": _windows(),
            "active_hwnd": G.window_helper.get_active_hwnd(),
            "enabled_hwnds": G.window_helper.get_enabled_hwnds(),
            "today": summary["today"],
            "sessions": summary["sessions"],
            "transfers": get_transfer_log(limit=10),
            "server_time": datetime.now().isoformat(timespec="seconds"),
        }

    @app.get("/api/mobile/session")
    def mobile_session(name: str = "", is_group: int = 0, limit: int = 40):
        name = (name or "").strip()
        if not name:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少会话名"})
        try:
            limit = max(1, min(int(limit or 40), 100))
        except (TypeError, ValueError):
            limit = 40

        if is_group or name in set(get_all_groups()):
            messages = get_group_messages(name)
            is_group = 1
        else:
            messages = get_contact_messages(name)
            is_group = 0
        if not messages:
            return JSONResponse(status_code=404, content={"ok": False, "error": "没有这个会话的记录"})

        return {
            "ok": True,
            "name": name,
            "is_group": bool(is_group),
            "total": len(messages),
            "messages": messages[-limit:],
        }

    # ==================== 手机端：控制 ====================

    def _do_start():
        if G.is_running:
            return {"ok": True, "message": "已在运行中"}
        if not G.window_helper.is_im_running():
            return {"ok": False, "error": "目标软件未运行"}
        c = get_config()
        err = _validate_ai_config(c)
        if err:
            return {"ok": False, "error": err}
        platform_cfg = (c.get("platforms", {}) or {}).get(
            c.get("active_platform", ""), {}) or {}
        if G.rate_limiter:
            G.rate_limiter.apply_overrides(platform_cfg.get("rate_limits"))
        if G.monitor:
            detection_cfg = platform_cfg.get("message_detection", {}) or {}
            G.monitor.set_detection_method(
                detection_cfg.get("method", "handlecount"),
                detection_cfg.get("poll_interval_ms", 10000),
            )
        G.is_running = True
        G.monitor.reset()
        G.monitor.start(on_message_detected)
        if getattr(G, "logger", None):
            G.logger.info("手机端启动自动回复")
        return {"ok": True, "message": "已启动"}

    def _do_stop():
        G.is_running = False
        with G.processing_lock:
            G.processing = False
        G.monitor.stop()
        if G.monitor.is_paused():
            G.monitor.resume()
        G.rate_limiter.unlock_messages()
        G.rpa_executor.kill_helper()
        G.window_helper.clear_active_hwnd()
        if getattr(G, "logger", None):
            G.logger.info("手机端停止自动回复")
        return {"ok": True, "message": "已停止"}

    @app.post("/api/mobile/control")
    def mobile_control(body: dict):
        action = str(body.get("action", "")).strip()
        if action == "start":
            result = _do_start()
        elif action == "stop":
            result = _do_stop()
        else:
            return JSONResponse(status_code=400, content={"ok": False, "error": "未知操作"})
        status = 200 if result.get("ok") else 409
        return JSONResponse(status_code=status, content=result)

    @app.post("/api/mobile/window")
    def mobile_window(body: dict):
        action = str(body.get("action", "")).strip()
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0

        if action == "select_all":
            G.window_helper.enable_all_hwnds()
        elif action == "toggle":
            if not hwnd or not G.window_helper.user32.IsWindow(hwnd):
                return JSONResponse(status_code=409, content={"ok": False, "error": "窗口无效或已关闭"})
            G.window_helper.toggle_hwnd_enabled(hwnd)
        elif action == "activate":
            if not hwnd or not G.window_helper.user32.IsWindow(hwnd):
                return JSONResponse(status_code=409, content={"ok": False, "error": "窗口无效或已关闭"})
            G.window_helper.set_active_hwnd(hwnd)
            G.window_helper.bring_to_front(hwnd)
        else:
            return JSONResponse(status_code=400, content={"ok": False, "error": "未知操作"})

        return {
            "ok": True,
            "windows": _windows(),
            "active_hwnd": G.window_helper.get_active_hwnd(),
            "enabled_hwnds": G.window_helper.get_enabled_hwnds(),
        }

    @app.post("/api/mobile/check")
    def mobile_check(body: dict):
        if not G.is_running:
            return JSONResponse(status_code=409, content={"ok": False, "error": "请先启动自动回复"})
        with G.processing_lock:
            if G.processing:
                return JSONResponse(status_code=409, content={"ok": False, "error": "正在处理中，请稍后"})
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0
        hwnd = _pick_hwnd(hwnd)
        if not hwnd:
            return JSONResponse(status_code=404, content={"ok": False, "error": "没有可用的聊天窗口"})

        pid = 0
        for w in _raw_windows():
            if int(w.get("hwnd", 0)) == hwnd:
                pid = int(w.get("pid", 0))
                break

        threading.Thread(
            target=on_message_detected,
            args=(0, hwnd, pid),
            daemon=True,
        ).start()
        if getattr(G, "logger", None):
            G.logger.info("手机端手动触发检查: hwnd=%s pid=%s", hwnd, pid)
        return {"ok": True, "hwnd": hwnd}

    # ==================== 手机端：配置 ====================

    @app.get("/api/mobile/config")
    def mobile_get_config():
        return {"ok": True, "config": _public_config()}

    def _as_float(value, low, high, label):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label}必须是数字")
        if not (low <= number <= high):
            raise ValueError(f"{label}需在 {low}~{high} 之间")
        return number

    def _as_int(value, low, high, label):
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label}必须是整数")
        if not (low <= number <= high):
            raise ValueError(f"{label}需在 {low}~{high} 之间")
        return number

    def _validate_value(key, value):
        if key in ("night_mode", "enable_group_reply", "group_reply_at_always",
                   "banned_words_enabled", "enable_memory", "recheck_after_reply"):
            return bool(value)
        if key == "system_prompt":
            text = str(value or "")
            if len(text) > 8000:
                raise ValueError("系统提示词最多 8000 字")
            return text
        if key == "reply_rate":
            return _as_float(value, 0, 1, "回复概率")
        if key == "group_reply_rate":
            return _as_float(value, 0, 1, "群聊回复概率")
        if key == "temperature":
            return _as_float(value, 0, 2, "温度")
        if key == "hourly_max":
            return _as_int(value, 1, 1000, "每小时上限")
        if key == "daily_max":
            return _as_int(value, 1, 10000, "每天上限")
        if key == "cooldown_after_reply":
            return _as_int(value, 0, 86400, "冷却时间")
        if key == "max_chinese_reply_len":
            return _as_int(value, 10, 2000, "中文回复上限")
        if key == "max_english_reply_len":
            return _as_int(value, 10, 4000, "英文回复上限")
        if key in ("night_start", "night_end"):
            text = str(value or "").strip()
            if not _TIME_RE.match(text):
                raise ValueError("时间格式应为 HH:MM")
            return text
        if key == "reply_language":
            text = str(value or "auto").strip()
            if text not in ("auto", "zh", "en"):
                raise ValueError("回复语言只支持 auto / zh / en")
            return text
        if key == "group_reply_mode":
            return (str(value or "smart").strip()[:20] or "smart")
        return value

    @app.put("/api/mobile/config")
    def mobile_update_config(body: dict):
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"ok": False, "error": "请求体格式错误"})
        # 始终基于最新配置局部更新，避免旧快照整体覆盖
        c = get_config()
        applied = {}
        try:
            for key, value in body.items():
                if key not in _MOBILE_CONFIG_KEYS:
                    continue
                c[key] = _validate_value(key, value)
                applied[key] = c[key]
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})

        if G.rate_limiter:
            G.rate_limiter.hourly_max = int(c.get("hourly_max", 50))
            G.rate_limiter.daily_max = int(c.get("daily_max", 300))
            G.rate_limiter.cooldown_seconds = int(c.get("cooldown_after_reply", 0))
            G.rate_limiter.reply_rate = float(c.get("reply_rate", 1))
            G.rate_limiter.night_mode = bool(c.get("night_mode", False))
            G.rate_limiter.night_start = c.get("night_start", "23:00")
            G.rate_limiter.night_end = c.get("night_end", "08:00")
            G.rate_limiter.update_base_limits(
                c.get("hourly_max", 50), c.get("daily_max", 300),
                c.get("cooldown_after_reply", 0), c.get("reply_rate", 1),
            )
        save_config()
        if getattr(G, "logger", None):
            G.logger.info("手机端更新配置: %s", ", ".join(sorted(applied.keys())))
        return {"ok": True, "config": _public_config(), "applied": sorted(applied.keys())}

    # ==================== 手机端：人工代发 / 截图 ====================

    def _current_contact():
        try:
            from ai.vision_analyzer import capture_chat_image
            from core.chat_recognizer import _ocr_contact_name
            img = capture_chat_image(G.window_helper)
            return _ocr_contact_name(img) or ""
        except Exception as exc:
            if getattr(G, "logger", None):
                G.logger.warning("手机端识别当前会话失败: %s", exc)
            return ""

    @app.post("/api/mobile/send")
    def mobile_send(body: dict):
        text = str(body.get("text") or "").strip()
        if not text:
            return JSONResponse(status_code=400, content={"ok": False, "error": "内容不能为空"})
        if len(text) > 300:
            return JSONResponse(status_code=400, content={"ok": False, "error": "单条不超过 300 字"})

        contact = str(body.get("contact") or "").strip()
        is_group = bool(body.get("is_group"))
        force = bool(body.get("force"))
        try:
            hwnd = int(body.get("hwnd") or 0)
        except (TypeError, ValueError):
            hwnd = 0

        with G.processing_lock:
            if G.processing:
                return JSONResponse(status_code=409, content={
                    "ok": False, "error": "自动回复正在处理消息，请稍后再发"})

        if not _send_lock.acquire(blocking=False):
            return JSONResponse(status_code=409, content={"ok": False, "error": "上一条消息还在发送"})
        try:
            hwnd = _pick_hwnd(hwnd)
            if not hwnd:
                return JSONResponse(status_code=404, content={"ok": False, "error": "没有可用的聊天窗口"})
            if not G.window_helper.is_hwnd_enabled(hwnd) and not force:
                return JSONResponse(status_code=409, content={
                    "ok": False, "error": "该窗口已停用，请先启用或选择强制发送"})

            G.window_helper.set_active_hwnd(hwnd)
            G.window_helper.bring_to_front(hwnd)
            time.sleep(0.25)

            current = _current_contact()
            verified = False
            if contact and current:
                if _same_name(current, contact):
                    verified = True
                elif not force:
                    return JSONResponse(status_code=409, content={
                        "ok": False,
                        "error": f"电脑当前打开的是「{current}」，不是「{contact}」",
                        "current_contact": current,
                        "unverified": False,
                    })
            elif not force:
                return JSONResponse(status_code=409, content={
                    "ok": False,
                    "error": "无法确认电脑当前打开的会话，请查看截图后选择强制发送",
                    "current_contact": current,
                    "unverified": True,
                })

            c = get_config()
            speed_min = int(c.get("typing_speed_min", 100) or 100)
            speed_max = int(c.get("typing_speed_max", 120) or 120)
            if speed_max < speed_min:
                speed_max = speed_min

            G.manual_send_active = True
            G.rate_limiter.lock_messages()
            G.monitor.pause(hwnd)
            try:
                ok = G.rpa_executor.send_message(
                    text,
                    speed_min=speed_min,
                    speed_max=speed_max,
                    input_mode=c.get("input_mode", "mixed"),
                    mixed_threshold=int(c.get("mixed_threshold", 60) or 60),
                    english_paste_threshold=int(c.get("english_paste_threshold", 70) or 70),
                )
            finally:
                G.monitor.resume(hwnd)
                G.rate_limiter.unlock_messages()
                G.manual_send_active = False

            if not ok:
                return JSONResponse(status_code=500, content={"ok": False, "error": "打字或发送失败，请查看电脑端日志"})

            # 只有确认会话一致时才记到目标联系人；强制发送时记到当前窗口，
            # 避免把消息写进错误的联系人记忆。
            mem_contact = contact if verified else (current or contact)
            if mem_contact:
                try:
                    if mem_contact in set(get_all_groups()):
                        add_group_message(mem_contact, "self", text, source="manual")
                    else:
                        add_message(mem_contact, "self", text, source="manual")
                except Exception:
                    pass
            if getattr(G, "logger", None):
                G.logger.info("手机端人工代发: contact=%s verified=%s len=%d",
                              contact or current or "当前窗口", verified, len(text))
            return {
                "ok": True,
                "sent": text,
                "current_contact": current or contact,
                "verified": verified,
            }
        finally:
            G.manual_send_active = False
            _send_lock.release()

    @app.get("/api/mobile/screenshot")
    def mobile_screenshot(hwnd: int = 0):
        from io import BytesIO
        from PIL import ImageGrab

        target = _pick_hwnd(hwnd)
        if not target:
            return JSONResponse(status_code=404, content={"ok": False, "error": "没有可用的聊天窗口"})
        try:
            G.window_helper.set_active_hwnd(target)
            G.window_helper.bring_to_front(target)
            time.sleep(0.3)
            rect = G.window_helper.get_window_rect(target)
            if not rect:
                return JSONResponse(status_code=404, content={"ok": False, "error": "无法获取窗口位置"})
            img = ImageGrab.grab(bbox=rect).convert("RGB")
        except Exception as exc:
            if getattr(G, "logger", None):
                G.logger.warning("手机端截图失败: %s", exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": "截图失败"})

        try:
            img.thumbnail((900, 1200))
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=82)
            return Response(
                content=buf.getvalue(),
                media_type="image/jpeg",
                headers={"Cache-Control": "no-store"},
            )
        except Exception:
            return JSONResponse(status_code=500, content={"ok": False, "error": "图片编码失败"})

    # ==================== 桌面端（仅本机） ====================

    @app.get("/api/mobile/access")
    async def mobile_get_access():
        c = get_config()
        enabled = bool(c.get("lan_access_enabled", False))
        return {
            "enabled": enabled,
            "boot_enabled": mobile_access.boot_enabled(),
            "restart_required": enabled != mobile_access.boot_enabled(),
            "port": mobile_access.get_port(),
        }

    @app.put("/api/mobile/access")
    async def mobile_set_access(body: dict):
        c = get_config()
        enabled = bool(body.get("enabled", False))
        c["lan_access_enabled"] = enabled
        save_config()
        if getattr(G, "logger", None):
            G.logger.info("局域网手机访问: %s（重启后生效）", "开启" if enabled else "关闭")
        return {
            "ok": True,
            "enabled": enabled,
            "restart_required": enabled != mobile_access.boot_enabled(),
        }

    @app.get("/api/mobile/pairing-info")
    async def mobile_pairing_info():
        c = get_config()
        enabled = bool(c.get("lan_access_enabled", False))
        return mobile_access.pairing_info(enabled)

    @app.post("/api/mobile/pairing-code/rotate")
    async def mobile_rotate_code():
        return {"ok": True, **mobile_access.rotate_pairing_code()}

    @app.get("/api/mobile/devices")
    async def mobile_devices():
        return {"devices": mobile_access.list_devices()}

    @app.delete("/api/mobile/devices/{device_id}")
    async def mobile_revoke_device(device_id: str):
        if not mobile_access.revoke_device(device_id):
            return JSONResponse(status_code=404, content={"ok": False, "error": "设备不存在"})
        if getattr(G, "logger", None):
            G.logger.info("已撤销手机设备: id=%s", device_id)
        return {"ok": True, "devices": mobile_access.list_devices()}