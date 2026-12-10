# -*- coding: utf-8 -*-
"""
多平台适配管理路由

功能：
1. /api/platforms — 列出/新增/删除/保存平台配置
2. /api/platforms/active — 获取/切换当前激活平台
3. /api/message-detection/test — 实时 HandleCount 数据（SSE 流，供前端调试）
4. /api/message-detection/status — 获取当前检测状态
"""
import ctypes
import logging
import threading
import time
from ctypes import wintypes

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

logger = logging.getLogger("routes_platform")

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
PROCESS_QUERY_INFORMATION = 0x0400


def register_platform_routes(app):
    """注册多平台管理路由"""

    # ====== 平台配置管理 ======
    # 注意：静态路由 /api/platforms/active 必须在动态路由 /api/platforms/{name} 之前注册，
    # 否则 FastAPI 会把 "active" 当成 {name} 参数，导致创建名为 "active" 的假平台。

    @app.get("/api/platforms")
    async def list_platforms():
        """列出所有平台配置"""
        from config_manager import get_config, save_config
        c = get_config()
        platforms = c.get("platforms", {})
        active = c.get("active_platform", "")

        # 清理历史遗留的 "active" 假平台（由路由冲突导致）
        if "active" in platforms:
            del platforms["active"]
            save_config()
            logger.info("已清理遗留的 'active' 假平台数据")

        # 返回平台名列表 + 每个平台的配置摘要
        result = {}
        for name, cfg in platforms.items():
            result[name] = {
                "window_configured": bool(cfg.get("window", {}).get("regions")),
                "window_enabled": cfg.get("window", {}).get("enabled", False),
                "detection_method": cfg.get("message_detection", {}).get("method", "handlecount"),
                "detection_threshold": cfg.get("message_detection", {}).get("threshold", 8),
                "detection_interval_ms": cfg.get("message_detection", {}).get("interval_ms", 1000),
                "poll_interval_ms": cfg.get("message_detection", {}).get("poll_interval_ms", 10000),
                "recognition_method": cfg.get("message_recognition", {}).get("method", "opencv"),
            }
        return {"code": 0, "platforms": result, "active": active}

    # ====== /active 静态路由（必须在 /{name} 之前注册）======

    @app.get("/api/platforms/active")
    async def get_active_platform():
        """获取当前激活平台"""
        from config_manager import get_config
        c = get_config()
        return {"code": 0, "active": c.get("active_platform", "")}

    @app.put("/api/platforms/active")
    async def set_active_platform(request: Request):
        """切换激活平台"""
        from config_manager import get_config, save_config
        import core.globals as G
        c = get_config()
        body = await request.json()
        name = body.get("name", "")
        if name not in c.get("platforms", {}):
            return {"code": -1, "message": f"平台 {name} 不存在"}

        c["active_platform"] = name
        save_config()

        # 应用平台配置到 window_helper
        platform_cfg = c["platforms"][name]
        window_cfg = platform_cfg.get("window", {})
        if G.window_helper:
            if window_cfg.get("enabled") and window_cfg.get("regions"):
                G.window_helper.set_custom_regions(
                    window_cfg["regions"], window_cfg.get("base_size")
                )
                G.window_helper.set_custom_window(
                    class_name=window_cfg.get("class") or None,
                    title=window_cfg.get("title") or None
                )
            else:
                G.window_helper.set_custom_regions(None)
                G.window_helper.set_custom_window(None, None)

        # 应用平台级频率限制
        if G.rate_limiter:
            G.rate_limiter.apply_overrides(platform_cfg.get("rate_limits"))

        # 运行中切换平台：检测方式变化时重启监控
        if G.is_running and G.monitor:
            detection_cfg = platform_cfg.get("message_detection", {}) or {}
            new_method = detection_cfg.get("method", "handlecount")
            old_method = getattr(G.monitor, "detection_method", "handlecount")
            G.monitor.set_detection_method(
                new_method, detection_cfg.get("poll_interval_ms", 10000))
            if new_method != old_method:
                from core.chat_replier import on_message_detected
                G.monitor.stop()
                G.monitor.start(on_message_detected)
                logger.info("平台切换：消息检测方式已重启为 %s", new_method)

        logger.info("激活平台已切换: %s", name)
        return {"code": 0, "message": "已切换", "active": name}

    # ====== /{name} 动态路由（排除 "active" 避免冲突）======

    @app.put("/api/platforms/{name}")
    async def save_platform(name: str, request: Request):
        """保存平台配置（整体替换）。微信默认平台不可修改。"""
        if name == "微信" or name == "active":
            return {"code": -1, "message": "该名称为保留名称，不可用于平台"}
        from config_manager import get_config, save_config
        c = get_config()
        body = await request.json()
        if "platforms" not in c:
            c["platforms"] = {}
        c["platforms"][name] = body
        save_config()
        # 保存的是当前激活平台时，立即应用平台级频率限制
        import core.globals as G
        if c.get("active_platform") == name and G.rate_limiter:
            G.rate_limiter.apply_overrides(body.get("rate_limits"))
        logger.info("平台配置已保存: %s", name)
        return {"code": 0, "message": "已保存"}

    @app.delete("/api/platforms/{name}")
    async def delete_platform(name: str):
        """删除平台配置（微信默认平台不可删除）"""
        from config_manager import get_config, save_config
        if name == "微信" or name == "active":
            return {"code": -1, "message": "该名称为保留名称，不可操作"}
        c = get_config()
        if name in c.get("platforms", {}):
            del c["platforms"][name]
            if c.get("active_platform") == name:
                # 切换到微信，并立即应用微信的窗口/频率/检测方式
                c["active_platform"] = "微信"
                import core.globals as G
                wx_cfg = c.get("platforms", {}).get("微信", {}) or {}
                if G.window_helper:
                    wx_win = wx_cfg.get("window", {}) or {}
                    if wx_win.get("enabled") and wx_win.get("regions"):
                        G.window_helper.set_custom_regions(
                            wx_win["regions"], wx_win.get("base_size"))
                        G.window_helper.set_custom_window(
                            class_name=wx_win.get("class") or None,
                            title=wx_win.get("title") or None)
                    else:
                        G.window_helper.set_custom_regions(None)
                        G.window_helper.set_custom_window(None, None)
                if G.rate_limiter:
                    G.rate_limiter.apply_overrides(wx_cfg.get("rate_limits"))
                if G.is_running and G.monitor:
                    det = wx_cfg.get("message_detection", {}) or {}
                    new_method = det.get("method", "handlecount")
                    old_method = getattr(G.monitor, "detection_method", "handlecount")
                    G.monitor.set_detection_method(
                        new_method, det.get("poll_interval_ms", 10000))
                    if new_method != old_method:
                        from core.chat_replier import on_message_detected
                        G.monitor.stop()
                        G.monitor.start(on_message_detected)
            save_config()
            logger.info("平台配置已删除: %s", name)
            return {"code": 0, "message": "已删除"}
        return {"code": -1, "message": "平台不存在"}

    # ====== 平台配置局部更新（用于各环节单独保存）======

    @app.patch("/api/platforms/{name}")
    async def update_platform_section(name: str, request: Request):
        """局部更新平台的某个配置段。微信默认平台不可修改。"""
        if name == "微信" or name == "active":
            return {"code": -1, "message": "该名称为保留名称，不可修改"}
        from config_manager import get_config, save_config
        import core.globals as G
        c = get_config()
        if name not in c.get("platforms", {}):
            return {"code": -1, "message": f"平台 {name} 不存在"}

        body = await request.json()
        section = body.get("section", "")  # window / message_detection / ...
        data = body.get("data", {})

        if section not in ("window", "message_detection", "unread_detection",
                           "message_recognition", "send_reply", "rate_limits"):
            return {"code": -1, "message": f"无效的配置段: {section}"}

        c["platforms"][name][section] = data
        save_config()

        # 频率限制实时应用到运行中的限流器
        if section == "rate_limits" and c.get("active_platform") == name and G.rate_limiter:
            G.rate_limiter.apply_overrides(data)

        # 如果更新的是当前激活平台的 window 配置，实时应用到 window_helper
        if section == "window" and c.get("active_platform") == name and G.window_helper:
            if data.get("enabled") and data.get("regions"):
                G.window_helper.set_custom_regions(data["regions"], data.get("base_size"))
                G.window_helper.set_custom_window(
                    class_name=data.get("class") or None,
                    title=data.get("title") or None
                )

        logger.info("平台 %s 的 %s 配置已更新", name, section)
        return {"code": 0, "message": "已更新"}

    @app.get("/api/platforms/{name}")
    async def get_platform_detail(name: str):
        """获取平台完整配置"""
        from config_manager import get_config
        c = get_config()
        if name not in c.get("platforms", {}):
            return {"code": -1, "message": f"平台 {name} 不存在"}
        return {"code": 0, "platform": name, "config": c["platforms"][name]}

    # ====== 消息检测调试 ======

    @app.get("/api/message-detection/test")
    async def test_message_detection(request: Request):
        """SSE 流：实时推送 HandleCount 变化数据

        查询参数:
            pid: 进程 ID（可选，不传则用当前激活平台的窗口 PID）
            interval: 轮询间隔毫秒（默认 500）
            duration: 持续时间秒（默认 30，最大 120）

        返回 SSE 事件:
            data: {"hc": 1234, "diff": 0, "time": "19:30:01"}
            ...
            data: {"type": "complete"}
        """
        import core.globals as G

        # 获取参数
        params = request.query_params
        interval = int(params.get("interval", "500")) / 1000.0
        duration = min(int(params.get("duration", "30")), 120)

        # 获取 PID
        pid = int(params.get("pid", "0"))
        if not pid:
            # 从当前激活平台的窗口获取 PID
            if G.window_helper:
                hwnd = G.window_helper.find_im_window()
                if hwnd:
                    pid_buf = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_buf))
                    pid = pid_buf.value

        if not pid:
            async def error_stream():
                yield f"data: {__import__('json').dumps({'type': 'error', 'message': '未找到目标进程，请先在窗口适配中锁定窗口'})}\n\n"
            return StreamingResponse(error_stream(), media_type="text/event-stream")

        def get_hc(pid_val):
            """获取进程 HandleCount"""
            handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid_val)
            if not handle:
                return None
            count = wintypes.DWORD()
            ok = kernel32.GetProcessHandleCount(handle, ctypes.byref(count))
            kernel32.CloseHandle(handle)
            return count.value if ok else None

        def event_stream():
            import json
            start_time = time.time()
            last_hc = get_hc(pid) or 0
            yield f"data: {json.dumps({'type': 'start', 'pid': pid, 'initial_hc': last_hc, 'interval_ms': int(interval * 1000)})}\n\n"

            while time.time() - start_time < duration:
                time.sleep(interval)
                current_hc = get_hc(pid)
                if current_hc is None:
                    yield f"data: {json.dumps({'type': 'error', 'message': '进程已退出'})}\n\n"
                    break
                diff = current_hc - last_hc
                now_str = time.strftime("%H:%M:%S")
                yield f"data: {json.dumps({'type': 'data', 'hc': current_hc, 'diff': diff, 'time': now_str})}\n\n"
                last_hc = current_hc

            yield f"data: {json.dumps({'type': 'complete'})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )

    @app.get("/api/message-detection/windows")
    async def list_detection_windows():
        """列出当前可检测的窗口（用于消息检测调试时选择窗口）"""
        import core.globals as G
        windows = []
        if G.window_helper:
            all_wins = G.window_helper.find_all_im_windows()
            for w in all_wins:
                windows.append({
                    "hwnd": w["hwnd"],
                    "pid": w["pid"],
                    "title": w.get("title", ""),
                    "rect": w.get("rect", (0, 0, 0, 0)),
                })
        return {"code": 0, "windows": windows}

    # ====== 未读检测调试 ======

    @app.post("/api/platform-debug/unread-detection")
    async def debug_unread_detection(request: Request):
        """未读检测调试：截图联系人列表 → 检测红点 → 返回截图+标注

        返回:
            code: 0
            screenshot: base64 联系人列表截图
            annotated: base64 标注图（红点用绿圈标出）
            dots: [{x, y, radius}, ...] 红点坐标
            rect: 联系人列表区域
        """
        import base64
        import cv2
        import core.globals as G
        from config_manager import get_config
        from detection.red_dot_detector import badge_config_from_unread_cfg
        from utils import window_capture

        if not G.window_helper:
            return {"code": -1, "message": "window_helper 未初始化"}

        hwnd = G.window_helper.find_im_window()
        if not hwnd:
            return {"code": -1, "message": "未找到目标窗口"}

        rect = G.window_helper.get_contact_list_rect(hwnd)
        if not rect:
            return {"code": -1, "message": "无法获取联系人列表区域"}

        c = get_config()
        platform_cfg = (c.get("platforms", {}) or {}).get(
            c.get("active_platform", ""), {}) or {}
        badge_cfg = badge_config_from_unread_cfg(
            platform_cfg.get("unread_detection", {}))

        # 网页平台优先后台抓图，避免调试时抢焦点
        cap = window_capture.capture_rect(
            hwnd, rect, prefer_background=(badge_cfg is not None))
        img = cap.get("image")
        if img is None:
            return {"code": -1, "message": f"截图失败: {cap.get('reason', '')}"}

        # 原始截图 base64
        _, buf = cv2.imencode('.png', img)
        screenshot_b64 = base64.b64encode(buf).decode('utf-8')

        sidebar_range = G.window_helper.get_red_dot_sidebar_range(hwnd)
        dpi_scale = G.window_helper.get_dpi_scale(hwnd)

        dots = []
        annotated = img.copy()
        if G.red_dot_detector:
            dots = G.red_dot_detector.detect_from_image(
                img, rect, sidebar_range=sidebar_range,
                dpi_scale=dpi_scale, badge_cfg=badge_cfg)
            # 在标注图上画绿圈
            for (sx, sy, radius) in dots:
                cv2.circle(annotated, (int(sx - rect[0]), int(sy - rect[1])), max(int(radius), 5), (0, 255, 0), 2)
                cv2.putText(annotated, f"({sx},{sy})", (int(sx - rect[0]) + 8, int(sy - rect[1])),
                           cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)

        _, buf2 = cv2.imencode('.png', annotated)
        annotated_b64 = base64.b64encode(buf2).decode('utf-8')

        # 导航「消息」按钮角标
        nav_badge = False
        nav_rect = G.window_helper.get_chat_button_rect(hwnd)
        if nav_rect and G.red_dot_detector:
            nav_cap = window_capture.capture_rect(
                hwnd, nav_rect, prefer_background=(badge_cfg is not None))
            if nav_cap.get("image") is not None:
                nav_badge = G.red_dot_detector.detect_chat_button_dot(
                    nav_rect, dpi_scale=dpi_scale, badge_cfg=badge_cfg,
                    capture=lambda: nav_cap["image"])

        logger.info("[未读检测调试] 区域=%s, 角标数=%d, 导航角标=%s, 抓图=%s",
                    rect, len(dots), nav_badge, cap.get("mode"))
        return {
            "code": 0,
            "screenshot": screenshot_b64,
            "annotated": annotated_b64,
            "dots": [{"x": int(x), "y": int(y), "radius": int(r)} for x, y, r in dots],
            "rect": list(rect),
            "dot_count": len(dots),
            "nav_badge": bool(nav_badge),
            "capture_mode": cap.get("mode", ""),
            "capture_ms": round(cap.get("elapsed_ms", 0.0), 1),
            "badge_mode": "web" if badge_cfg else "legacy",
        }

    # ====== 未读轮询调试 ======

    @app.post("/api/platform-debug/poll-scan")
    async def debug_poll_scan():
        """执行一次未读轮询扫描（不触发自动回复）。"""
        from detection.unread_poller import UnreadPoller
        import core.globals as G

        poller = UnreadPoller(interval_ms=10000)
        # 调试扫描允许在监控停止时滚动；临时绕过执行器的停止检查，
        # 扫描本身 trigger=False，不会发送消息。
        old_stop = getattr(G.rpa_executor, "_stop_check", None) if G.rpa_executor else None
        if G.rpa_executor:
            G.rpa_executor._stop_check = lambda: False
        try:
            result = poller.scan_once(allow_when_stopped=True, trigger=False)
        finally:
            if G.rpa_executor:
                G.rpa_executor._stop_check = old_stop
        return {"code": 0, "result": result}

    @app.post("/api/platform-debug/force-cooldown")
    async def debug_force_cooldown(request: Request):
        """临时冷却某个未读会话（按角标 y 定位），用于测试时排除指定会话。"""
        import core.globals as G
        from config_manager import get_config
        from core.conversation_cooldown import get_cooldown, row_fingerprint
        from detection.red_dot_detector import badge_config_from_unread_cfg
        from utils import window_capture

        body = await request.json()
        if body.get("clear"):
            get_cooldown().reset()
            return {"code": 0, "message": "已清空所有会话冷却"}

        target_y = float(body.get("y", 0))
        seconds = int(body.get("seconds", 1800))
        if not G.window_helper or not G.red_dot_detector:
            return {"code": -1, "message": "组件未初始化"}

        hwnd = G.window_helper.find_im_window()
        contact_rect = G.window_helper.get_contact_list_rect(hwnd) if hwnd else None
        if not hwnd or not contact_rect:
            return {"code": -1, "message": "未找到目标窗口或会话列表"}

        c = get_config()
        platform_cfg = (c.get("platforms", {}) or {}).get(
            c.get("active_platform", ""), {}) or {}
        badge_cfg = badge_config_from_unread_cfg(
            platform_cfg.get("unread_detection", {}))
        dpi = G.window_helper.get_dpi_scale(hwnd)
        sidebar = G.window_helper.get_red_dot_sidebar_range(hwnd)

        cap = window_capture.capture_rect(hwnd, contact_rect)
        img = cap.get("image")
        if img is None:
            return {"code": -1, "message": f"截图失败: {cap.get('reason', '')}"}

        dots = G.red_dot_detector.detect_from_image(
            img, contact_rect, sidebar_range=sidebar,
            dpi_scale=dpi, badge_cfg=badge_cfg)
        if not dots:
            return {"code": -1, "message": "当前没有可见角标"}

        nearest = min(dots, key=lambda d: abs(d[1] - target_y))
        if abs(nearest[1] - target_y) > 82 * dpi * 0.6:
            return {"code": -1, "message": "指定 y 附近没有角标"}

        key = row_fingerprint(img, contact_rect, nearest, dpi)
        get_cooldown().force_cooldown(key, seconds)
        logger.info("[临时冷却] 角标=(%s,%s) key=%s 冷却 %ds",
                    nearest[0], nearest[1], key[:8], seconds)
        return {
            "code": 0,
            "key": key[:8],
            "dot": {"x": int(nearest[0]), "y": int(nearest[1]), "radius": int(nearest[2])},
            "seconds": seconds,
        }

    @app.post("/api/platform-debug/convert-voice")
    async def debug_convert_voice(request: Request):
        """把当前会话最新的对方语音转成文字，用于调试。"""
        from config_manager import get_config
        from core.voice_handler import convert_voices
        body = await request.json()
        count = max(1, min(int(body.get("count", 1)), 3))
        result = convert_voices(get_config(), count=count)
        return {"code": 0, "result": result}

    @app.post("/api/platform-debug/disengage-chat")
    async def debug_disengage_chat():
        """执行一次网页平台脱钩（点最下面的已读会话行），用于调试。"""
        import core.globals as G
        from config_manager import get_config
        from core.web_disengage import disengage_web_chat

        # 调试时允许在未启动状态下执行点击，结束后恢复
        _was_running = G.is_running
        if not _was_running:
            G.is_running = True
        try:
            result = disengage_web_chat(get_config())
        finally:
            G.is_running = _was_running
        return {"code": 0, "result": result}

    # ====== 消息识别调试 ======

    @app.post("/api/platform-debug/message-recognition")
    async def debug_message_recognition(request: Request):
        """消息识别调试：截图聊天区 → OpenCV 气泡检测 → OCR 群名 → 返回结果

        返回:
            code: 0
            screenshot: base64 聊天区截图
            annotated: base64 标注图（气泡边框+左右线）
            strip_image: base64 竖条图（发给 AI 的）
            bubbles_info: [{role, text, is_name, x, y, w, h}, ...]
            contact_name: OCR 识别的联系人名
            bubble_count: 气泡数
        """
        import base64
        import cv2
        import numpy as np
        from PIL import ImageGrab
        import core.globals as G
        from config_manager import get_config

        if not G.window_helper:
            return {"code": -1, "message": "window_helper 未初始化"}

        hwnd = G.window_helper.find_im_window()
        if not hwnd:
            return {"code": -1, "message": "未找到目标窗口"}

        c = get_config()
        platform_cfg = (c.get("platforms", {}) or {}).get(
            c.get("active_platform", ""), {}) or {}
        recognition_method = (platform_cfg.get("message_recognition", {}) or {}).get(
            "method", "opencv")

        # 截图聊天区
        from ai.vision_analyzer import capture_chat_image
        img = capture_chat_image(
            G.window_helper, prefer_background=(recognition_method == "raw_vision"))
        if img is None:
            return {"code": -1, "message": "聊天截图失败"}

        # 原始截图 base64
        _, buf = cv2.imencode('.png', img)
        screenshot_b64 = base64.b64encode(buf).decode('utf-8')

        if recognition_method == "raw_vision":
            from core.chat_recognizer import _recognize_raw_chat_image
            raw = _recognize_raw_chat_image(c, img)
            return {
                "code": 0,
                "recognition_method": "raw_vision",
                "screenshot": screenshot_b64,
                "contact_name": raw.get("contact_name", ""),
                "has_message": raw.get("has_message", False),
                "messages": raw.get("messages", []),
                "message_count": len(raw.get("messages", []) or []),
                "summary": "原始截图识别（忽略资料卡/系统通知）",
            }

        result = {"code": 0, "screenshot": screenshot_b64,
                  "recognition_method": "opencv"}

        # OpenCV 气泡检测
        opencv_enabled = c.get("opencv_bubble_enabled", True)
        if opencv_enabled:
            try:
                from detection.bubble_verifier import create_bubble_strip
                crop_params = G.window_helper.get_bubble_crop_params()
                line_params = G.window_helper.get_bubble_lines()
                strip_image, bubbles_info = create_bubble_strip(
                    img,
                    enable_group_reply=c.get("enable_group_reply", True),
                    crop_params=crop_params,
                    line_params=line_params,
                )

                if bubbles_info:
                    # 生成标注图
                    annotated = img.copy()
                    for b in bubbles_info:
                        x, y, w, h = b.get("x", 0), b.get("y", 0), b.get("w", 0), b.get("h", 0)
                        color = (0, 255, 0) if b.get("role") == "self" else (0, 165, 255)
                        cv2.rectangle(annotated, (x, y), (x + w, y + h), color, 2)
                        label = b.get("role", "?")
                        if b.get("is_name"):
                            label = "name"
                            color = (255, 0, 255)
                        cv2.putText(annotated, label, (x, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)

                    _, buf2 = cv2.imencode('.png', annotated)
                    result["annotated"] = base64.b64encode(buf2).decode('utf-8')

                    if strip_image is not None:
                        _, buf3 = cv2.imencode('.png', strip_image)
                        result["strip_image"] = base64.b64encode(buf3).decode('utf-8')

                    result["bubbles_info"] = bubbles_info
                    result["bubble_count"] = len(bubbles_info)

                    self_count = sum(1 for b in bubbles_info if b.get("role") == "self")
                    other_count = sum(1 for b in bubbles_info if b.get("role") == "other")
                    name_count = sum(1 for b in bubbles_info if b.get("is_name"))
                    result["summary"] = f"气泡 {len(bubbles_info)} 个（自己 {self_count} / 他人 {other_count} / 群名 {name_count}）"
                else:
                    result["annotated"] = screenshot_b64
                    result["bubble_count"] = 0
                    result["summary"] = "未检测到气泡"
            except Exception as e:
                logger.error("[消息识别调试] OpenCV 失败: %s", e)
                result["annotated"] = screenshot_b64
                result["bubble_count"] = 0
                result["summary"] = f"OpenCV 检测失败: {e}"

            # OCR 群名
            try:
                ocr_rect = G.window_helper.get_ocr_name_bar_rect()
                top_offset = ocr_rect.get("top", 4)
                crop_y = top_offset + ocr_rect.get("height", 44)
                crop_x = ocr_rect.get("width", 308)
                if img.shape[0] > crop_y and img.shape[1] > crop_x:
                    name_bar = img[top_offset:crop_y, :crop_x]
                    name_bar_3x = cv2.resize(name_bar, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_LANCZOS4)
                    from core.chat_recognizer import _ocr
                    ocr_result, _ = _ocr(name_bar_3x)
                    if ocr_result:
                        ocr_texts = [item[1] for item in ocr_result if item[1] and float(item[2]) > 0.5]
                        if ocr_texts:
                            result["contact_name"] = " ".join(ocr_texts).strip()
                        else:
                            result["contact_name"] = ""
                    else:
                        result["contact_name"] = ""
            except Exception as e:
                logger.warning("[消息识别调试] OCR 失败: %s", e)
                result["contact_name"] = ""

        logger.info("[消息识别调试] 气泡数=%s, 联系人=%s", result.get("bubble_count"), result.get("contact_name"))
        return result

    # ====== 发送设置调试 ======

    @app.post("/api/platform-debug/send-reply")
    async def debug_send_reply(request: Request):
        """发送设置调试：点击输入框 → 输入测试文字 → 回车发送

        请求体:
            {"test_text": "测试消息", "dry_run": true}
            dry_run=true 时只点击输入框不实际发送

        返回:
            code: 0
            steps: [{step, action, result, detail}, ...]
            input_box_rect: 输入框区域
        """
        import core.globals as G
        from config_manager import get_config

        if not G.window_helper:
            return {"code": -1, "message": "window_helper 未初始化"}
        if not G.rpa_executor:
            return {"code": -1, "message": "rpa_executor 未初始化"}

        body = await request.json()
        test_text = body.get("test_text", "测试消息")
        dry_run = body.get("dry_run", False)

        hwnd = G.window_helper.find_im_window()
        if not hwnd:
            return {"code": -1, "message": "未找到目标窗口"}

        steps = []

        # 步骤1：获取输入框区域
        input_rect = G.window_helper.get_input_box_rect(hwnd)
        if input_rect:
            steps.append({"step": 1, "action": "获取输入框区域", "result": "success",
                         "detail": f"区域=({input_rect[0]},{input_rect[1]})-({input_rect[2]},{input_rect[3]})"})
        else:
            steps.append({"step": 1, "action": "获取输入框区域", "result": "fail", "detail": "无法获取输入框矩形"})
            return {"code": -1, "message": "无法获取输入框", "steps": steps}

        # 调试发送需要绕过“未启动”的停止检查；覆盖激活/点击/输入/回车全流程
        _was_running = G.is_running
        if not _was_running:
            G.is_running = True

        # 步骤2：激活窗口
        try:
            G.rpa_executor.activate_im()
            import time
            time.sleep(0.3)
            steps.append({"step": 2, "action": "激活目标窗口", "result": "success", "detail": "窗口已激活"})
        except Exception as e:
            G.is_running = _was_running
            steps.append({"step": 2, "action": "激活目标窗口", "result": "fail", "detail": str(e)})
            return {"code": -1, "message": "激活窗口失败", "steps": steps}

        # 步骤3：点击输入框
        try:
            import random
            il, it, ir, ib = input_rect
            # 输入框边缘/内边距可能不聚焦，点击中心附近
            fx = (il + ir) // 2 + random.randint(-10, 10)
            fy = (it + ib) // 2 + random.randint(-6, 6)
            clicked = G.rpa_executor.click_at(fx, fy)
            time.sleep(0.3)
            if clicked is False:
                G.is_running = _was_running
                steps.append({"step": 3, "action": "点击输入框", "result": "fail",
                              "detail": "鼠标点击子进程返回失败"})
                return {"code": -1, "message": "点击输入框失败", "steps": steps}
            steps.append({"step": 3, "action": "点击输入框", "result": "success",
                         "detail": f"点击位置=({fx},{fy})"})
        except Exception as e:
            G.is_running = _was_running
            steps.append({"step": 3, "action": "点击输入框", "result": "fail", "detail": str(e)})
            return {"code": -1, "message": "点击输入框失败", "steps": steps}

        if dry_run:
            G.is_running = _was_running
            steps.append({"step": 4, "action": "试运行模式", "result": "skip", "detail": "未实际发送（试运行）"})
            logger.info("[发送设置调试] 试运行完成，未实际发送")
            return {"code": 0, "steps": steps, "input_box_rect": list(input_rect), "dry_run": True}

        try:
            # 步骤4：输入文字
            try:
                c = get_config()
                typed_ok = G.rpa_executor.type_text(
                    test_text, input_mode=c.get("input_mode", "wubi"))
                time.sleep(0.3)
                if not typed_ok:
                    steps.append({"step": 4, "action": "输入测试文字", "result": "fail",
                                  "detail": "输入子进程返回失败"})
                    return {"code": -1, "message": "输入文字失败", "steps": steps}
                steps.append({"step": 4, "action": "输入测试文字", "result": "success",
                             "detail": f"已输入: {test_text}"})
            except Exception as e:
                steps.append({"step": 4, "action": "输入测试文字", "result": "fail", "detail": str(e)})
                return {"code": -1, "message": "输入文字失败", "steps": steps}

            # 步骤5：按回车发送
            try:
                enter_ok = G.rpa_executor._send_enter_isolated()
                time.sleep(0.3)
                if not enter_ok:
                    steps.append({"step": 5, "action": "按回车发送", "result": "fail",
                                  "detail": "回车子进程返回失败"})
                    return {"code": -1, "message": "回车发送失败", "steps": steps}
                steps.append({"step": 5, "action": "按回车发送", "result": "success", "detail": "已发送"})
            except Exception as e:
                steps.append({"step": 5, "action": "按回车发送", "result": "fail", "detail": str(e)})
                return {"code": -1, "message": "回车发送失败", "steps": steps}

            logger.info("[发送设置调试] 发送完成: %s", test_text)
            return {"code": 0, "steps": steps, "input_box_rect": list(input_rect), "dry_run": False}
        finally:
            G.is_running = _was_running
