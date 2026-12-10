# -*- coding: utf-8 -*-
"""
预演 & OpenCV 标注预览 路由

功能：
1. /api/opencv-preview — 给定聊天截图，用当前裁剪参数+双线位置生成带标注的预览图
2. /api/dry-run — SSE 流式推送预演全流程，每一步带介绍
3. /api/simulate-message — 模拟收到消息，触发处理流程
4. /api/dry-run-status — 获取当前预演状态
"""
import base64
import json
import logging
import threading
import time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

logger = logging.getLogger("routes_preview")


def register_preview_routes(app):
    """注册预演 & OpenCV 预览路由"""

    # ====== OpenCV 标注预览 ======
    @app.post("/api/opencv-preview")
    async def opencv_preview(request: Request):
        """生成 OpenCV 气泡检测的标注预览图

        请求体:
        {
            "image": "base64编码的聊天截图",  // 可选，不传则自动截图
            "crop_params": {"top": 65, "left": 53, "right": 61},  // 可选
            "line_params": {"right_margin": 27, "left_margin": 12}  // 可选
        }

        返回:
        {
            "code": 0,
            "annotated_image": "base64编码的标注图",
            "bubbles_info": [...],
            "crop_params": {...},
            "line_params": {...}
        }
        """
        try:
            import cv2
            import numpy as np
            import core.globals as G
            if G is None or G.window_helper is None:
                return {"code": -1, "message": "系统未初始化"}

            body = await request.json()
            crop_params = body.get("crop_params")
            line_params = body.get("line_params")

            # 获取聊天截图
            img = None
            if body.get("image"):
                # 用前端传的截图
                img_data = base64.b64decode(body["image"])
                img_array = np.frombuffer(img_data, dtype=np.uint8)
                img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
            else:
                # 自动截图当前聊天区
                from ai.vision_analyzer import capture_chat_image
                img = capture_chat_image(G.window_helper)

            if img is None:
                return {"code": -1, "message": "无法获取聊天截图"}

            # 如果没传参数，从 window_helper 获取
            if crop_params is None:
                crop_params = G.window_helper.get_bubble_crop_params()
            if line_params is None:
                line_params = G.window_helper.get_bubble_lines()

            logger.info("[opencv_preview] crop_params=%s, line_params=%s, custom_regions=%s",
                        crop_params, line_params,
                        G.window_helper.get_custom_regions().get("bubble_left_line") if G.window_helper.get_custom_regions() else None)

            # 调用 bubble_verifier 生成标注图
            from detection.bubble_verifier import create_bubble_strip, _preprocess_image, TOP_CROP, LEFT_EXCLUDE, RIGHT_EXCLUDE, RIGHT_LINE_MARGIN, LEFT_LINE_MARGIN

            # 先生成竖条图和 bubbles_info
            strip_image, bubbles_info = create_bubble_strip(
                img,
                enable_group_reply=True,
                crop_params=crop_params,
                line_params=line_params,
            )

            # 生成标注图（和 debug_recorder 中一样的标注逻辑）
            _top_c = crop_params.get("top", TOP_CROP)
            _left_c = crop_params.get("left", LEFT_EXCLUDE)
            _right_c = crop_params.get("right", RIGHT_EXCLUDE)
            _right_margin = line_params.get("right_margin", RIGHT_LINE_MARGIN)
            _left_margin = line_params.get("left_margin", LEFT_LINE_MARGIN)

            # 裁剪后的图
            cropped, img_w, img_h = _preprocess_image(img, crop_params)
            vis = cropped.copy()

            right_line_x = img_w - _right_margin
            left_line_x = _left_margin

            # 绘制右分界线（self 判断线）— 红色
            cv2.line(vis, (right_line_x, 0), (right_line_x, img_h), (0, 0, 255), 2)
            cv2.putText(vis, f"R-self({right_line_x})", (right_line_x + 3, 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)

            # 绘制左分界线（other/name 判断线）— 蓝色
            cv2.line(vis, (left_line_x, 0), (left_line_x, img_h), (255, 0, 0), 2)
            cv2.putText(vis, f"L-other({left_line_x})", (left_line_x + 3, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 0, 0), 1)

            # 绘制裁剪参数标注
            cv2.putText(vis, f"crop: T={_top_c} L={_left_c} R={_right_c}",
                        (5, img_h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)

            # 绘制气泡边框和名称框（直接复用 create_bubble_strip 的结果，不重新检测）
            color_map = {"self": (0, 255, 0), "other": (255, 165, 0)}
            for b in bubbles_info:
                bx, by, bw, bh = b.get("x", 0), b.get("y", 0), b.get("w", 0), b.get("h", 0)
                if bw == 0 or bh == 0:
                    continue
                role = b.get("role", "other")
                is_name = b.get("is_name", False)
                if is_name:
                    cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), (255, 0, 255), 2)
                    cv2.putText(vis, "NAME", (bx, by - 4),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 0, 255), 1)
                else:
                    c = color_map.get(role, (128, 128, 128))
                    cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), c, 2)
                    cv2.putText(vis, role, (bx, by - 4),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.35, c, 1)

            # 转换为 base64
            _, buf = cv2.imencode('.png', vis)
            annotated_b64 = base64.b64encode(buf).decode('utf-8')

            # 同时返回竖条图（如果有）
            strip_b64 = None
            if strip_image is not None:
                _, sbuf = cv2.imencode('.png', strip_image)
                strip_b64 = base64.b64encode(sbuf).decode('utf-8')

            return {
                "code": 0,
                "annotated_image": annotated_b64,
                "strip_image": strip_b64,
                "bubbles_info": bubbles_info,
                "crop_params": crop_params,
                "line_params": line_params,
            }
        except Exception as e:
            logger.error("OpenCV 预览失败: %s", e, exc_info=True)
            return {"code": -1, "message": str(e)}

    # ====== 预演状态管理 ======
    _dry_run_state = {
        "running": False,
        "current_step": 0,
        "total_steps": 0,
        "steps": [],
        "step_descriptions": [],
        "error": None,
        "thread": None,
    }
    _dry_run_lock = threading.Lock()

    # 预演步骤定义（带详细介绍）
    DRY_RUN_STEPS = [
        {"key": "init", "name": "初始化", "desc": "检查目标软件是否运行，获取窗口句柄"},
        {"key": "activate_window", "name": "激活窗口", "desc": "将目标聊天软件窗口激活到前台"},
        {"key": "find_red_dots", "name": "检测红点", "desc": "截图联系人列表，用 OpenCV 检测红色像素，过滤侧边栏范围，找到未读消息红点"},
        {"key": "click_contact", "name": "点击联系人", "desc": "在红点位置附近随机点击，打开第一个未读会话"},
        {"key": "capture_chat", "name": "截图聊天区", "desc": "截取聊天内容区域的屏幕图像"},
        {"key": "opencv_bubble", "name": "OpenCV 气泡检测", "desc": "裁剪聊天区（去掉顶部工具栏/左侧头像列/右侧边距），用轮廓检测找气泡，双线判断 self/other 身份，检测群聊名称标签"},
        {"key": "ocr_name", "name": "OCR 名称栏", "desc": "裁切顶部名称栏区域，用 RapidOCR 识别联系人名/群名"},
        {"key": "vision_ai", "name": "视觉 AI 识别", "desc": "将 OpenCV 竖条图（或原始截图）发送给视觉 AI，识别每条消息的文字内容"},
        {"key": "group_check", "name": "群聊检测", "desc": "根据 OpenCV NAME 标签或联系人名中的括号数字判断是否群聊"},
        {"key": "filter_check", "name": "过滤检查", "desc": "检查白名单/黑名单/群聊开关/转人工等过滤条件"},
        {"key": "generate_reply", "name": "生成回复", "desc": "将识别到的消息+记忆+提示词发送给聊天 AI，生成回复内容"},
        {"key": "type_reply", "name": "输入回复", "desc": "在输入框中模拟人工打字（带随机速度和错字率）输入回复内容"},
        {"key": "send_reply", "name": "发送回复", "desc": "点击发送按钮或按回车键发送回复"},
        {"key": "next_contact", "name": "下一个未读", "desc": "检查是否还有未读会话，如有则继续处理下一个"},
        {"key": "resume_monitor", "name": "恢复监控", "desc": "所有未读处理完毕，恢复 HandleCount 监控"},
    ]

    @app.get("/api/dry-run")
    async def dry_run_stream():
        """SSE 流式推送预演全流程

        每一步推送一个 SSE 事件：
        data: {"step": 0, "key": "init", "name": "初始化", "desc": "...", "status": "running"}
        ...
        data: {"step": 0, "key": "init", "name": "初始化", "status": "done", "detail": "..."}
        ...
        data: {"type": "complete"}  // 全部完成
        """

        def event_stream():
            try:
                with _dry_run_lock:
                    if _dry_run_state["running"]:
                        yield f"data: {json.dumps({'type': 'error', 'message': '已有预演在运行中'})}\n\n"
                        return
                    _dry_run_state["running"] = True
                    _dry_run_state["error"] = None
                    _dry_run_state["current_step"] = 0

                import core.globals as G

                for i, step in enumerate(DRY_RUN_STEPS):
                    if not _dry_run_state["running"]:
                        yield f"data: {json.dumps({'type': 'cancelled'})}\n\n"
                        return

                    _dry_run_state["current_step"] = i

                    # 推送步骤开始
                    yield f"data: {json.dumps({'type': 'step_start', 'step': i, 'key': step['key'], 'name': step['name'], 'desc': step['desc']})}\n\n"

                    # 执行步骤（模拟，不真正操作）
                    detail = ""
                    try:
                        detail = _execute_dry_run_step(step["key"], G)
                    except Exception as e:
                        detail = f"步骤异常: {e}"
                        logger.warning("预演步骤 %s 异常: %s", step["key"], e)

                    # 推送步骤完成
                    yield f"data: {json.dumps({'type': 'step_done', 'step': i, 'key': step['key'], 'detail': detail})}\n\n"

                    # 步骤间延迟，让用户看清楚
                    time.sleep(1.0)

                _dry_run_state["current_step"] = len(DRY_RUN_STEPS)
                yield f"data: {json.dumps({'type': 'complete', 'total_steps': len(DRY_RUN_STEPS)})}\n\n"
            except Exception as e:
                logger.error("预演失败: %s", e, exc_info=True)
                yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
            finally:
                with _dry_run_lock:
                    _dry_run_state["running"] = False

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )

    @app.post("/api/dry-run/stop")
    async def stop_dry_run():
        """停止预演"""
        with _dry_run_lock:
            _dry_run_state["running"] = False
        return {"code": 0, "message": "已停止"}

    @app.get("/api/dry-run/status")
    async def dry_run_status():
        """获取预演状态"""
        with _dry_run_lock:
            return {
                "running": _dry_run_state["running"],
                "current_step": _dry_run_state["current_step"],
                "total_steps": len(DRY_RUN_STEPS),
                "steps": DRY_RUN_STEPS,
            }

    # ====== 模拟消息 ======
    @app.post("/api/simulate-message")
    async def simulate_message(request: Request):
        """模拟收到消息，触发处理流程

        请求体:
        {
            "message": "你好，在吗？",   // 模拟的消息内容
            "contact_name": "测试联系人", // 模拟的联系人名
            "is_group": false             // 是否群聊
        }

        不真正操作鼠标键盘，只走识别→AI→生成回复的流程，
        跳过红点检测和点击操作，直接用模拟数据。
        """
        _tracing = None
        try:
            import core.globals as G
            if G is None:
                return {"code": -1, "message": "系统未初始化"}

            body = await request.json()
            message_text = body.get("message", "测试消息")
            contact_name = body.get("contact_name", "测试联系人")
            is_group = body.get("is_group", False)

            # 可选 history：之前的对话（不含本次 message），用于验证多轮话题节奏
            history = body.get("history") or []
            simulated_messages = []
            if isinstance(history, list):
                for item in history:
                    if not isinstance(item, dict):
                        continue
                    role = str(item.get("role") or "other").strip().lower()
                    content = str(item.get("content") or "").strip()
                    if not content:
                        continue
                    simulated_messages.append({
                        "role": role if role in ("self", "other") else "other",
                        "content": content,
                        "sender": contact_name,
                    })
            simulated_messages.append({
                "role": "other", "content": message_text, "sender": contact_name,
            })

            from core import tracing as _tracing
            _tracing.start_turn(contact=contact_name, is_group=is_group,
                                trigger={"source": "simulate"})
            _tracing.set_contact(contact_name, platform="simulate", is_group=is_group)
            _tracing.record("recognition", {
                "contact": contact_name,
                "is_group": is_group,
                "messages": simulated_messages,
                "history_count": max(0, len(simulated_messages) - 1),
                "simulated": True,
            })

            from config_manager import get_config
            c = get_config()

            # 模拟识别结果
            simulated_result = {
                "contact_name": contact_name,
                "messages": simulated_messages,
                "is_group": is_group,
                "group_member_count": 3 if is_group else 0,
            }

            # 调用 AI 生成回复（不真正发送）
            from core.chat_replier import _validate_ai_config
            from core.app_helpers import get_active_model_config
            from ai.reply_generator import generate_reply
            config_error = _validate_ai_config(c)
            if config_error:
                return {"code": -1, "message": f"AI配置错误: {config_error}"}

            _chat_key, _chat_model, _chat_url = get_active_model_config(c, "chat")

            # 候选：抓取 → 过滤 → 评分（模拟不发送）
            from ai.script_lookup import prepare_candidates
            _v_key, _v_model, _v_url = get_active_model_config(c, "vision")
            _score_model = (c.get("script_lookup_score_model") or "").strip() or _v_model or _chat_model
            if _v_model and _score_model == _v_model:
                _score_key, _score_url = _v_key, _v_url
            else:
                _score_key, _score_url = _chat_key, _chat_url
            candidates_report = prepare_candidates(
                simulated_result["messages"],
                is_group=is_group,
                api_key=_score_key,
                model=_score_model,
                base_url=_score_url,
            )
            reference_hint = candidates_report.get("reference_hint")
            selected_candidates = candidates_report.get("selected") or []
            _tracing.record("candidates", candidates_report)

            _skill = {"core": "", "reference": ""}
            try:
                from ai.skill_loader import build_skill_prompt
                _skill = build_skill_prompt(simulated_result["messages"], is_group=is_group)
            except Exception as skill_exc:
                logger.warning("预览加载恋爱军师技能失败: %s", skill_exc)

            _tracing.record("skill", {
                "core": _skill.get("core", ""),
                "reference": _skill.get("reference", ""),
                "active": bool(_skill.get("core")),
            })
            _tracing.record("mode", {"model_mode": "text", "selected": "text"})
            _tracing.set_mode("text")
            reply = generate_reply(
                messages=simulated_result["messages"],
                context_messages=simulated_result["messages"],
                api_key=_chat_key,
                model=_chat_model,
                base_url=_chat_url,
                system_prompt=c.get("system_prompt", ""),
                contact_name=contact_name,
                is_group=is_group,
                reference_hint=reference_hint,
                skill_core=_skill.get("core") or None,
                skill_reference=_skill.get("reference") or None,
            )

            # 质量分析
            try:
                from ai import reply_quality
                quality = reply_quality.analyze_reply(reply, selected_candidates, simulated_result["messages"])
                _tracing.record("style_check", quality["style"])
                _tracing.record("adoption", quality["adoption"])
                _tracing.record("chat_rhythm", quality["chat_rhythm"])
            except Exception as quality_exc:
                logger.warning("预览回复质量分析失败: %s", quality_exc)

            _tracing.finish("simulated" if reply else "failed",
                            reason=None if reply else "empty_reply",
                            final_reply=reply)

            return {
                "code": 0,
                "simulated_input": {
                    "contact_name": contact_name,
                    "message": message_text,
                    "is_group": is_group,
                    "history_count": max(0, len(simulated_messages) - 1),
                },
                "ai_reply": reply,
                "message": "模拟完成（未真正发送）",
            }
        except Exception as e:
            logger.error("模拟消息失败: %s", e, exc_info=True)
            if _tracing is not None:
                _tracing.finish("failed", reason=f"simulate_exception: {e}")
            return {"code": -1, "message": str(e)}


def _execute_dry_run_step(step_key, G):
    """执行单个预演步骤（只读操作，不修改任何状态）"""
    detail = ""

    if step_key == "init":
        if G and G.window_helper:
            running = G.window_helper.is_im_running()
            hwnd = G.window_helper.find_im_window()
            detail = f"目标软件运行中: {running}, 窗口句柄: {hwnd}"
        else:
            detail = "系统未初始化"

    elif step_key == "activate_window":
        if G and G.window_helper:
            hwnd = G.window_helper.find_im_window()
            if hwnd:
                rect = G.window_helper.get_window_rect(hwnd)
                detail = f"窗口 {hwnd}, 位置: {rect}"
            else:
                detail = "未找到窗口"
        else:
            detail = "跳过"

    elif step_key == "find_red_dots":
        if G and G.window_helper:
            contact_rect = G.window_helper.get_contact_list_rect()
            if contact_rect:
                detail = f"联系人列表区域: {contact_rect}，开始检测红点..."
                # 真正检测红点（只读操作）
                try:
                    from detection.red_dot_detector import RedDotDetector
                    sidebar_range = G.window_helper.get_red_dot_sidebar_range()
                    dpi_scale = G.window_helper.get_dpi_scale()
                    detector = RedDotDetector(contact_rect)
                    dots = detector.detect(contact_rect, sidebar_range=sidebar_range, dpi_scale=dpi_scale)
                    detail += f" 检测到 {len(dots)} 个红点"
                except Exception as e:
                    detail += f" 检测异常: {e}"
            else:
                detail = "无法获取联系人列表区域"
        else:
            detail = "跳过"

    elif step_key == "click_contact":
        detail = "（预演模式）在红点位置附近随机点击，打开未读会话"

    elif step_key == "capture_chat":
        if G and G.window_helper:
            chat_rect = G.window_helper.get_chat_area_rect()
            if chat_rect:
                detail = f"聊天区区域: {chat_rect}，截图中..."
                try:
                    from ai.vision_analyzer import capture_chat_image
                    img = capture_chat_image(G.window_helper)
                    if img is not None:
                        detail += f" 截图成功: {img.shape[1]}x{img.shape[0]}px"
                    else:
                        detail += " 截图失败"
                except Exception as e:
                    detail += f" 截图异常: {e}"
            else:
                detail = "无法获取聊天区区域"
        else:
            detail = "跳过"

    elif step_key == "opencv_bubble":
        if G and G.window_helper:
            try:
                from ai.vision_analyzer import capture_chat_image
                img = capture_chat_image(G.window_helper)
                if img is not None:
                    from detection.bubble_verifier import create_bubble_strip
                    crop_params = G.window_helper.get_bubble_crop_params()
                    line_params = G.window_helper.get_bubble_lines()
                    strip, bubbles = create_bubble_strip(
                        img, enable_group_reply=True,
                        crop_params=crop_params, line_params=line_params
                    )
                    detail = f"裁剪参数: {crop_params}, 双线: {line_params}, 检测到 {len(bubbles)} 个气泡"
                    # 统计角色
                    self_count = sum(1 for b in bubbles if b.get("role") == "self")
                    other_count = sum(1 for b in bubbles if b.get("role") == "other")
                    name_count = sum(1 for b in bubbles if b.get("is_name"))
                    detail += f" (自己:{self_count}, 对方:{other_count}, 名称标签:{name_count})"
                else:
                    detail = "截图失败，无法检测"
            except Exception as e:
                detail = f"检测异常: {e}"
        else:
            detail = "跳过"

    elif step_key == "ocr_name":
        if G and G.window_helper:
            try:
                ocr_rect = G.window_helper.get_ocr_name_bar_rect()
                detail = f"名称栏区域: top={ocr_rect['top']}, height={ocr_rect['height']}, width={ocr_rect['width']}"
            except Exception as e:
                detail = f"异常: {e}"
        else:
            detail = "跳过"

    elif step_key == "vision_ai":
        detail = "（预演模式）将竖条图发送给视觉 AI 识别消息内容"
        # 如果有 AI 配置，可以真正调用
        if G:
            from config_manager import get_config
            c = get_config()
            if c.get("vision_api_key"):
                detail += "（已检测到视觉AI配置，可真实识别）"
            else:
                detail += "（未配置视觉AI，预演跳过）"

    elif step_key == "group_check":
        detail = "（预演模式）根据 OpenCV NAME 标签判断是否群聊"

    elif step_key == "filter_check":
        detail = "（预演模式）检查白名单/黑名单/群聊开关/转人工等过滤条件"

    elif step_key == "generate_reply":
        detail = "（预演模式）将消息+记忆+提示词发送给聊天 AI 生成回复"
        if G:
            from config_manager import get_config
            c = get_config()
            if c.get("chat_api_key"):
                detail += "（已检测到聊天AI配置，可真实生成）"
            else:
                detail += "（未配置聊天AI，预演跳过）"

    elif step_key == "type_reply":
        detail = "（预演模式）在输入框模拟人工打字输入回复（带随机速度和错字率）"

    elif step_key == "send_reply":
        detail = "（预演模式）点击发送按钮或按回车键发送回复"

    elif step_key == "next_contact":
        detail = "（预演模式）检查是否还有未读会话，如有则继续处理"

    elif step_key == "resume_monitor":
        detail = "（预演模式）所有未读处理完毕，恢复 HandleCount 监控"

    return detail
