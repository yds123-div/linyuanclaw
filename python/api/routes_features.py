# -*- coding: utf-8 -*-
"""
Lin渊Claw - API 路由：转人工、知识库、Token 统计、聊天模式
"""
from fastapi import UploadFile, File
from fastapi.responses import JSONResponse
import os


def register_feature_routes(app):
    """注册转人工/知识库/Token/模式路由"""

    from ai.human_transfer import (
        get_transfer_log, clear_transfer_log, play_alert_sound,
    )
    from ai.knowledge_base import (
        upload_file as kb_upload_file,
        list_files as kb_list_files,
        delete_file as kb_delete_file,
        get_total_chars as kb_get_total_chars,
        load_chunks as kb_load_chunks,
    )
    from ai.token_stats_storage import (
        get_all_stats, reset_current as _reset_token_current,
        clear_history as _clear_history,
    )
    from ai.chat_modes import (
        get_all_modes, get_mode, get_active_mode,
        set_active_mode, save_mode, delete_mode,
        is_mode_enabled, set_mode_enabled,
    )
    from config_manager import get_config, save_config
    import core.globals as G

    # ==================== 转人工 API ====================

    @app.get("/api/human-transfer/config")
    async def api_get_human_transfer_config():
        c = get_config()
        return {"human_transfer": c.get("human_transfer", {})}

    @app.put("/api/human-transfer/config")
    async def api_update_human_transfer_config(body: dict):
        c = get_config()
        ht = c.get("human_transfer", {})
        for key, value in body.items():
            if key in ("enabled", "keyword_enabled", "ai_sentiment_enabled", "cooldown_seconds",
                        "sound_enabled", "sound_file", "keywords"):
                ht[key] = value
        c["human_transfer"] = ht
        save_config()
        G.logger.info("转人工配置已更新: %s", body)
        return {"ok": True, "human_transfer": ht}

    @app.get("/api/human-transfer/log")
    async def api_get_transfer_log(limit: int = 50, contact: str = ""):
        return {"log": get_transfer_log(limit=limit, contact=contact)}

    @app.delete("/api/human-transfer/log")
    async def api_clear_transfer_log():
        clear_transfer_log()
        return {"ok": True, "message": "转人工记录已清空"}

    @app.post("/api/human-transfer/test-sound")
    async def api_test_alert_sound():
        c = get_config()
        ht = c.get("human_transfer", {})
        play_alert_sound(
            sound_file=ht.get("sound_file", ""),
            sound_enabled=True,
        )
        return {"ok": True, "message": "提示音已播放"}

    # ==================== 知识库 API ====================

    @app.get("/api/knowledge/list")
    async def api_knowledge_list():
        files = kb_list_files()
        total_chars = kb_get_total_chars()
        return {"files": files, "total_files": len(files), "total_chars": total_chars}

    @app.post("/api/knowledge/upload")
    async def api_knowledge_upload(file: UploadFile = File(...)):
        ALLOWED_EXTS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".text"}
        ext = os.path.splitext(file.filename or "")[1].lower()
        if ext not in ALLOWED_EXTS:
            allowed_list = ", ".join(sorted(ALLOWED_EXTS))
            err_msg = f"不支持的文件格式 '{ext}'，支持: {allowed_list}"
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": err_msg},
            )

        content = await file.read()
        if len(content) > 10 * 1024 * 1024:
            return JSONResponse(status_code=400, content={"ok": False, "error": "文件大小不能超过 10MB"})

        result = kb_upload_file(content, file.filename or "unknown.txt")
        return result

    @app.delete("/api/knowledge/{filename}")
    async def api_knowledge_delete(filename: str):
        import urllib.parse
        filename = urllib.parse.unquote(filename)
        result = kb_delete_file(filename)
        if not result.get("ok"):
            return JSONResponse(status_code=404, content=result)
        return result

    @app.post("/api/knowledge/retrieve")
    async def api_knowledge_retrieve(body: dict):
        """测试检索：输入一句话，返回命中的章节块（供前端调试面板使用）。"""
        query = str(body.get("query", "")).strip()
        files = body.get("files")
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, list):
            files = None
        try:
            top_k = int(body.get("top_k", 5) or 5)
        except Exception:
            top_k = 5
        top_k = max(1, min(top_k, 20))
        if not query:
            return {"ok": False, "error": "query 不能为空", "results": []}
        try:
            from ai.knowledge_retrieval import retrieve
            results = retrieve(query, files, top_k=top_k, max_chars=6000)
        except Exception as e:
            G.logger.error("知识库测试检索失败: %s", e)
            return {"ok": False, "error": str(e), "results": []}
        for item in results:
            item["preview"] = (item.pop("text", "") or "")[:400]
        return {"ok": True, "results": results}

    @app.get("/api/knowledge/sections")
    async def api_knowledge_sections(filename: str = ""):
        """返回知识库章节目录（测试面板展示用）。"""
        if filename:
            files = [filename]
        else:
            files = [f.get("filename", "") for f in kb_list_files()]
        try:
            chunks = kb_load_chunks([f for f in files if f])
        except Exception as e:
            G.logger.error("读取知识库目录失败: %s", e)
            return {"ok": False, "error": str(e), "sections": []}
        sections = [{
            "id": c.get("id", ""),
            "file": c.get("file", ""),
            "path": c.get("path", []),
            "char_count": c.get("char_count", 0),
            "sensitive": c.get("sensitive", []),
        } for c in chunks]
        return {"ok": True, "sections": sections}

    # ==================== Token 统计 API ====================

    @app.get("/api/token-stats")
    async def get_token_stats():
        all_stats = get_all_stats()
        current = all_stats["current"]
        cumulative = all_stats["cumulative"]
        
        vision = {
            "vision_total_tokens": current.get("vision_total_tokens", 0),
            "vision_input_tokens": current.get("vision_input_tokens", 0),
            "vision_output_tokens": current.get("vision_output_tokens", 0),
            "vision_call_count": current.get("vision_call_count", 0),
        }
        chat = {
            "chat_total_tokens": current.get("chat_total_tokens", 0),
            "chat_input_tokens": current.get("chat_input_tokens", 0),
            "chat_output_tokens": current.get("chat_output_tokens", 0),
            "chat_call_count": current.get("chat_call_count", 0),
        }
        multimodal = {
            "multimodal_total_tokens": current.get("multimodal_total_tokens", 0),
            "multimodal_input_tokens": current.get("multimodal_input_tokens", 0),
            "multimodal_output_tokens": current.get("multimodal_output_tokens", 0),
            "multimodal_call_count": current.get("multimodal_call_count", 0),
        }
        
        return {
            "vision": vision,
            "chat": chat,
            "multimodal": multimodal,
            "current": {
                "total_tokens": current.get("vision_total_tokens", 0) + current.get("chat_total_tokens", 0) + current.get("multimodal_total_tokens", 0),
                "total_input_tokens": current.get("vision_input_tokens", 0) + current.get("chat_input_tokens", 0) + current.get("multimodal_input_tokens", 0),
                "total_output_tokens": current.get("vision_output_tokens", 0) + current.get("chat_output_tokens", 0) + current.get("multimodal_output_tokens", 0),
                "total_calls": current.get("vision_call_count", 0) + current.get("chat_call_count", 0) + current.get("multimodal_call_count", 0),
            },
            "cumulative": cumulative,
            "history": all_stats.get("history", []),
        }

    @app.post("/api/token-stats/reset")
    async def reset_token_stats():
        _reset_token_current()
        return {"message": "Token 统计已重置（已保存到历史记录）", "status": "ok"}

    @app.post("/api/token-stats/clear-history")
    async def clear_token_history():
        _clear_history()
        return {"message": "历史记录已清除", "status": "ok"}

    # ==================== 聊天模式 API ====================

    @app.get("/api/modes")
    async def api_get_modes():
        return {"modes": get_all_modes(), "active_mode": get_active_mode(), "mode_enabled": is_mode_enabled()}

    @app.put("/api/modes/toggle")
    async def api_toggle_modes(body: dict):
        enabled = bool(body.get("enabled", True))
        set_mode_enabled(enabled)
        return {"ok": True, "mode_enabled": enabled}

    # ⚠️ active 路由必须放在 {name:path} 之前！否则 /modes/{name:path} 会贪婪匹配
    @app.put("/api/modes/active/{name:path}")
    async def api_set_active_mode(name: str):
        set_active_mode(name)
        return {"active_mode": get_active_mode()}

    @app.put("/api/modes/active")
    async def api_clear_active_mode():
        set_active_mode("")
        return {"active_mode": ""}

    @app.get("/api/modes/{name:path}")
    async def api_get_mode(name: str):
        m = get_mode(name)
        if not m:
            return {"error": f"模式 '{name}' 不存在"}
        return m

    @app.put("/api/modes/{name:path}")
    async def api_save_mode(name: str, body: dict):
        result = save_mode(name, body)
        if not result:
            return {"error": "模式名称不能为空"}
        return result

    @app.delete("/api/modes/{name:path}")
    async def api_delete_mode(name: str):
        if not delete_mode(name):
            return {"error": f"模式 '{name}' 不存在"}
        return {"ok": True}

    @app.post("/api/modes/create")
    async def api_create_mode(body: dict):
        try:
            result = save_mode("", body)
            if not result:
                return {"error": "模式名称不能为空"}
            return {
                "modes": get_all_modes(),
                "active_mode": get_active_mode(),
                **result,
            }
        except Exception as e:
            G.logger.error("创建聊天模式失败: %s", e)
            return {"error": f"创建失败: {e}"}

    # ==================== 多微信窗口 API ====================

    @app.post("/api/toggle-wechat-window")
    async def api_toggle_wechat_window(body: dict):
        """切换某微信窗口的回复启用/禁用状态（多选模式）

        请求体:
          {"hwnd": 12345}               → 切换单个窗口
          {"action": "select_all"}      → 全选（清空 enabled_hwnds，空=全部启用）
        返回: {"ok": true, "enabled": true/false, "enabled_hwnds": [...]}
        """
        hwnd = body.get("hwnd", 0)
        action = body.get("action", "")

        if action == "select_all":
            # 全选：清空 enabled_hwnds（空=全部启用）
            G.window_helper.enable_all_hwnds()
            G.logger.info("多窗口: 全选（全部启用回复）")
            return {"ok": True, "enabled": True, "enabled_hwnds": G.window_helper.get_enabled_hwnds()}

        if not hwnd or hwnd <= 0:
            return {"ok": False, "error": "hwnd 参数无效"}

        # 验证窗口是否仍有效
        if not G.window_helper.user32.IsWindow(hwnd):
            return {"ok": False, "error": "窗口句柄无效或已关闭"}

        # ★ 切换该窗口的启用/禁用状态
        new_state = G.window_helper.toggle_hwnd_enabled(hwnd)
        # ★ 如果启用，把该窗口弹到前台让用户看到
        if new_state:
            G.window_helper.bring_to_front(hwnd)
        G.logger.info("多窗口: hwnd=%s %s", hwnd, "启用" if new_state else "禁用")
        return {"ok": True, "enabled": new_state, "enabled_hwnds": G.window_helper.get_enabled_hwnds()}

    @app.post("/api/switch-wechat-window")
    async def api_switch_wechat_window(body: dict):
        """手动切换当前激活的微信窗口，并自动把目标窗口弹到前台

        hwnd=0 表示"全部回复"模式：不锁定到任何窗口，所有窗口消息都响应
        hwnd>0 表示锁定到指定窗口，只回复该窗口的消息
        """
        hwnd = body.get("hwnd", 0)
        if hwnd == 0:
            # 全部回复模式：清除窗口锁定，由 MessageMonitor 自动路由
            G.window_helper.clear_active_hwnd()
            G.window_helper.enable_all_hwnds()
            G.logger.info("切换到全部回复模式（不锁定窗口）")
            return {"ok": True, "message": "已切换到全部回复模式"}
        # 验证窗口是否仍有效
        if not G.window_helper.user32.IsWindow(hwnd):
            return {"ok": False, "error": "窗口句柄无效或已关闭"}
        G.window_helper.set_active_hwnd(hwnd)
        # ★ 自动把目标窗口弹到桌面前台，让用户直观看到选中的是哪个
        G.window_helper.bring_to_front(hwnd)
        G.logger.info("前端手动切换微信窗口: hwnd=%s（已弹到前台）", hwnd)
        return {"ok": True, "message": f"已切换到窗口 hwnd={hwnd}"}

    @app.get("/api/wechat-windows")
    async def api_get_wechat_windows():
        """获取所有微信窗口列表及当前激活窗口"""
        windows = G.window_helper.find_all_im_windows()
        active_hwnd = G.window_helper.get_active_hwnd()
        return {
            "windows": windows,
            "active_hwnd": active_hwnd,
            "count": len(windows),
        }
