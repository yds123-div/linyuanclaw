# -*- coding: utf-8 -*-
"""
Lin渊Claw - API 路由：核心功能（状态/启停/配置/硬件指纹/授权代理/用户切换）
Cython 编译后为 .pyd，防止反编译暴露路由结构和配置默认值。
"""
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from core.app_init import DEFAULT_CONFIG


# ==================== 配置更新模型 ====================
class ConfigUpdate(BaseModel):
    vision_provider: str = DEFAULT_CONFIG["vision_provider"]
    vision_base_url: str = DEFAULT_CONFIG["vision_base_url"]
    vision_api_key: str = ""
    vision_model: str = DEFAULT_CONFIG["vision_model"]
    chat_provider: str = DEFAULT_CONFIG["chat_provider"]
    chat_base_url: str = DEFAULT_CONFIG["chat_base_url"]
    chat_api_key: str = ""
    chat_model: str = DEFAULT_CONFIG["chat_model"]
    model_mode: str = DEFAULT_CONFIG["model_mode"]
    multimodal_provider: str = DEFAULT_CONFIG["multimodal_provider"]
    multimodal_base_url: str = DEFAULT_CONFIG["multimodal_base_url"]
    multimodal_api_key: str = ""
    multimodal_model: str = DEFAULT_CONFIG["multimodal_model"]
    system_prompt: str = DEFAULT_CONFIG["system_prompt"]
    reply_rate: float = 1
    hourly_max: int = 50
    daily_max: int = 300
    night_mode: bool = False
    night_start: str = "23:00"
    night_end: str = "08:00"
    cooldown_after_reply: int = 0
    typing_speed_min: int = 100
    typing_speed_max: int = 120
    typo_rate: float = 0
    max_contacts_per_round: int = 5
    poll_interval_ms: int = 1000
    handle_threshold: int = 8
    enable_memory: bool = True
    memory_max_context: int = 50
    memory_max_storage_gb: float = 5.0
    input_mode: str = "mixed"
    mixed_threshold: int = 60
    reply_language: str = "auto"
    english_paste_threshold: int = 70
    max_chinese_reply_len: int = 100
    max_english_reply_len: int = 200
    product_recommend_enabled: bool = False
    products: list = []
    auto_fetch_contact_id: bool = False
    opencv_bubble_enabled: bool = True
    contact_id_screenshot_enabled: bool = True
    recheck_after_reply: bool = True
    temperature: float = 0.5
    chat_button_fallback: bool = True
    enable_group_reply: bool = True
    my_display_name: str = ""
    group_reply_rate: float = 1
    group_reply_mode: str = "smart"
    group_reply_whitelist: list = []
    group_reply_at_always: bool = True
    private_reply_whitelist: list = []
    banned_words: list = []
    banned_words_enabled: bool = False
    banned_words_mode: str = "exact"
    banned_words_action: str = "star"
    human_transfer: dict = {}

    dpi_scale: str = "auto"  # auto=自动检测, 1.0/1.25/1.5/1.75/2.0=手动指定

    model_config = {"extra": "allow"}


# ==================== 硬件指纹缓存 ====================
_cached_hardware_data = None
_hw_computing = False


def _get_cached_hardware():
    """获取硬件指纹（带缓存）"""
    global _cached_hardware_data, _hw_computing
    if _cached_hardware_data is not None:
        return _cached_hardware_data
    if _hw_computing:
        return {"hardware_id": "", "hardware_info": {}, "_computing": True}
    _hw_computing = True
    try:
        from auth import get_hardware_id as _hwid, get_hardware_info as _hwinfo
        _cached_hardware_data = {"hardware_id": _hwid(), "hardware_info": _hwinfo()}
        import logging
        logging.getLogger("main").info("硬件指纹已计算完成: %s", _cached_hardware_data["hardware_id"])
    except ImportError:
        import logging
        logging.getLogger("main").info("auth 模块未找到（开发模式正常，跳过硬件指纹计算）")
        _cached_hardware_data = {"hardware_id": "dev_mode", "hardware_info": {}}
    except Exception as e:
        import logging
        logging.getLogger("main").error("计算硬件指纹失败: %s", e)
        _cached_hardware_data = {"hardware_id": "", "hardware_info": {}}
    finally:
        _hw_computing = False
    return _cached_hardware_data


# ==================== 用户配置切换 ====================
_CURRENT_USER = ""


def _get_user_config_file(user_id: str):
    """获取指定用户的配置文件路径"""
    from config_manager import get_user_config_dir
    import os
    cfg_dir = get_user_config_dir()
    safe_name = user_id.replace("+", "_").replace("/", "_")
    return os.path.join(cfg_dir, f"config_user_{safe_name}.json")


def _switch_user_config(user_id: str):
    """切换到指定用户的配置：先保存当前用户配置，再加载目标用户配置"""
    global _CURRENT_USER
    from config_manager import get_user_config_dir, load_config as _reload_global, set_active_user, get_config, save_config
    import os
    import shutil as _shutil
    import logging
    logger = logging.getLogger("main")
    cfg_dir = get_user_config_dir()
    config_file = os.path.join(cfg_dir, "config.json")
    try:
        # 1. 如果有当前用户且配置文件存在，保存当前配置
        if _CURRENT_USER and os.path.exists(config_file):
            _save_current_user_config(_CURRENT_USER)
        # 2. 切换用户
        _CURRENT_USER = user_id
        set_active_user(user_id)  # 同步到 config_manager，save_config 会用到
        user_file = _get_user_config_file(user_id)
        os.makedirs(cfg_dir, exist_ok=True)
        # 3. 如果该用户有配置文件，复制为当前配置；否则保持现有配置
        if os.path.exists(user_file):
            _shutil.copy2(user_file, config_file)
            logger.info("已切换到用户 %s 的配置", user_id)
        else:
            logger.info("用户 %s 无历史配置，使用当前配置", user_id)
        # 4. 同步更新全局 config_manager
        try:
            _reload_global(config_file)
            # 重新应用 DEFAULT_CONFIG，修复被污染的空值字段
            _reloaded = get_config()
            for k, v in DEFAULT_CONFIG.items():
                _reloaded.setdefault(k, v)
            save_config()  # 立即保存修复后的配置
        except Exception as e:
            logger.warning("同步全局配置失败: %s", e)
    except Exception as e:
        logger.error("切换用户配置失败: %s", e)


def _save_current_user_config(user_id: str):
    """将当前 config.json 保存到指定用户的配置文件"""
    from config_manager import get_user_config_dir
    import os
    import shutil as _shutil
    import logging
    logger = logging.getLogger("main")
    cfg_dir = get_user_config_dir()
    config_file = os.path.join(cfg_dir, "config.json")
    try:
        if not user_id:
            return
        user_file = _get_user_config_file(user_id)
        if os.path.exists(config_file):
            _shutil.copy2(config_file, user_file)
            logger.info("已保存用户 %s 的配置", user_id)
    except Exception as e:
        logger.error("保存用户配置失败: %s", e)


# ==================== 路由注册 ====================
def register_core_routes(app):
    """注册所有核心路由到 FastAPI app"""
    import os
    import core.globals as G
    from config_manager import get_config, save_config
    from core.app_helpers import _validate_ai_config
    from ai.chat_memory import set_max_storage_gb
    from core.chat_replier import on_message_detected
    import logging
    logger = logging.getLogger("main")

    # auth_proxy 延迟导入（可能不存在于开发环境）
    try:
        from auth_proxy import proxy_request, is_allowed
    except ImportError:
        proxy_request = None
        is_allowed = None

    @app.get("/api/auth/client-js")
    async def get_encrypted_client_js():
        """返回解密后的 auth_client.js（生产环境从 .enc 解密，开发环境直接读原始文件）"""
        import sys
        frontend_dir = get_frontend_dir()

        if getattr(sys, 'frozen', False):
            # 生产环境：读取加密的 .enc 文件并解密
            enc_path = os.path.join(frontend_dir, 'auth_client.enc')
            if not os.path.isfile(enc_path):
                raise HTTPException(status_code=500, detail="auth_client.enc not found")
            try:
                with open(enc_path, 'rb') as f:
                    encrypted_data = f.read()
                from core.crypto_helper import decrypt_js
                js_content = decrypt_js(encrypted_data)
                return Response(
                    content=js_content,
                    media_type="application/javascript",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
                )
            except Exception as e:
                logger.error("解密 auth_client.enc 失败: %s", e)
                raise HTTPException(status_code=500, detail="Failed to decrypt client JS")
        else:
            # 开发模式：直接返回原始 JS 文件
            js_path = os.path.join(frontend_dir, 'auth_client.js')
            if not os.path.isfile(js_path):
                raise HTTPException(status_code=404, detail="auth_client.js not found")
            with open(js_path, 'r', encoding='utf-8') as f:
                js_content = f.read()
            return Response(
                content=js_content.encode('utf-8'),
                media_type="application/javascript",
                headers={"Cache-Control": "no-store"},
            )

    @app.get("/api/auth/config-status")
    async def auth_config_status():
        """授权配置状态。

        仅供源码运行（非 PyInstaller 打包）的本地开发模式使用：
        当没有配置 LYCLAW_AUTH_SERVER 时，前端跳过登录层直接进入主界面。
        打包版仍按原授权流程执行。
        """
        import sys as _sys
        configured = False
        try:
            from auth_proxy import get_auth_server_url
            configured = bool(get_auth_server_url())
        except Exception:
            configured = False
        return {
            "configured": configured,
            "dev": not getattr(_sys, "frozen", False),
        }

    @app.post("/api/auth/sign-license")
    async def sign_license_data(request: Request):
        """对授权数据进行 HMAC-SHA256 签名（签名逻辑在 .pyd 中，不可逆向）"""
        import json
        try:
            body = await request.json()
            payload = body.get("payload", "")
            if not payload:
                return {"signature": ""}
        except Exception:
            return {"signature": ""}

        try:
            import hmac
            import hashlib
            from _security_core import _derive_key
            # 使用与 _encode_session 相同的密钥派生方式
            key = _derive_key("license_sign", "hmac_sha256")
            sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
            # 取前 16 字符作为签名（与原前端逻辑格式兼容）
            return {"signature": sig[:16]}
        except ImportError:
            # 开发模式回退
            import hmac as _hmac
            import hashlib as _hl
            dev_key = _hl.sha256(b"linyuanclaw-dev-sign").digest()
            sig = _hmac.new(dev_key, payload.encode("utf-8"), _hl.sha256).hexdigest()
            return {"signature": sig[:16]}
        except Exception as e:
            logger.error("签名失败: %s", e)
            return {"signature": ""}

    @app.get("/api/auth/token")
    async def get_api_token():
        """生成并返回 API 访问令牌（用于生产环境全局中间件认证）"""
        try:
            from _security_core import _generate_token
            token = _generate_token()
            return {"code": 0, "token": token}
        except ImportError:
            # 开发模式回退
            import uuid, hmac, hashlib, time
            session_id = uuid.uuid4().hex
            sig = hmac.new(b"linyuanclaw-dev", session_id.encode(), hashlib.sha256).hexdigest()[:16]
            return {"code": 0, "token": f"{sig}{session_id}"}

    @app.get("/api/auth/shared-secret")
    async def get_shared_secret():
        """返回运行时签名密钥（仅限本地 Electron 主进程调用）

        安全设计:
        - 此接口在白名单中（/api/auth 前缀），不要求 token 和签名
        - 但只应在 Electron 主进程通过 localhost 访问
        - 返回的密钥用于 HMAC-SHA256 请求签名，每台机器每次启动都不同
        - 攻击者无法从静态前端代码中获取此密钥
        """
        from api.auth_middleware import get_shared_secret as _get_secret
        secret = _get_secret()
        return {"code": 0, "secret": secret}

    # 多微信窗口缓存（避免高频 status 轮询触发重 EnumWindows）
    _wcache = {"windows": [], "time": 0}

    @app.get("/api/status")
    async def get_status():
        import time as _time
        with G.processing_lock:
            proc = G.processing
        # 多微信窗口信息（缓存 3 秒，避免高频轮询时反复 EnumWindows）
        now = _time.time()
        if now - _wcache["time"] > 3:
            try:
                _wcache["windows"] = G.window_helper.find_all_im_windows()
                _wcache["time"] = now
            except Exception:
                pass
        return {
            "running": G.is_running,
            "im_running": G.window_helper.is_im_running(),
            "processing": proc,
            "monitor_running": G.monitor.is_running(),
            "rate_limiter": G.rate_limiter.get_stats(),
            "ai_ready": _validate_ai_config(get_config()) is None,
            "wechat_windows": _wcache["windows"],
            "wechat_window_count": len(_wcache["windows"]),
            "active_hwnd": G.window_helper.get_active_hwnd(),
            "enabled_hwnds": G.window_helper.get_enabled_hwnds(),
        }

    @app.get("/api/hardware_id")
    async def get_hardware_id_endpoint():
        data = _get_cached_hardware()
        return {"code": 0, "data": data}

    @app.post("/api/start")
    async def start():
        if G.is_running:
            return {"message": "已在运行中"}
        try:
            from api.routes_ext import is_external_active

            if is_external_active():
                raise HTTPException(409, "external_session_active: 先结束 MCP 外部会话")
        except ImportError:
            pass
        if not G.window_helper.is_im_running():
            raise HTTPException(400, "目标软件未运行")
        err = _validate_ai_config(get_config())
        if err:
            raise HTTPException(400, err)
        c = get_config()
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
        logger.info("自动回复已启动")
        return {"message": "已启动", "status": "ok"}

    @app.post("/api/stop")
    async def stop():
        G.is_running = False
        with G.processing_lock:
            G.processing = False
        G.monitor.stop()
        if G.monitor.is_paused():
            G.monitor.resume()
        G.rate_limiter.unlock_messages()
        G.rpa_executor.kill_helper()
        G.window_helper.clear_active_hwnd()
        logger.info("已强制停止所有操作")
        return {"message": "已停止", "status": "ok"}

    @app.get("/api/config")
    async def get_api_config():
        c = get_config()
        return {
            "vision_provider": c.get("vision_provider", DEFAULT_CONFIG["vision_provider"]),
            "vision_base_url": c.get("vision_base_url", DEFAULT_CONFIG["vision_base_url"]),
            "vision_api_key": c.get("vision_api_key", ""),
            "vision_model": c.get("vision_model", DEFAULT_CONFIG["vision_model"]),
            "chat_provider": c.get("chat_provider", DEFAULT_CONFIG["chat_provider"]),
            "chat_base_url": c.get("chat_base_url", DEFAULT_CONFIG["chat_base_url"]),
            "chat_api_key": c.get("chat_api_key", ""),
            "chat_model": c.get("chat_model", DEFAULT_CONFIG["chat_model"]),
            "model_mode": c.get("model_mode", DEFAULT_CONFIG["model_mode"]),
            "multimodal_provider": c.get("multimodal_provider", DEFAULT_CONFIG["multimodal_provider"]),
            "multimodal_base_url": c.get("multimodal_base_url", DEFAULT_CONFIG["multimodal_base_url"]),
            "multimodal_api_key": c.get("multimodal_api_key", ""),
            "multimodal_model": c.get("multimodal_model", DEFAULT_CONFIG["multimodal_model"]),
            "system_prompt": c.get("system_prompt", DEFAULT_CONFIG["system_prompt"]),
            "reply_rate": c.get("reply_rate", 1),
            "hourly_max": c.get("hourly_max", 50), "daily_max": c.get("daily_max", 300),
            "night_mode": c.get("night_mode", False),
            "night_start": c.get("night_start", "23:00"), "night_end": c.get("night_end", "08:00"),
            "cooldown_after_reply": c.get("cooldown_after_reply", 0),
            "typing_speed_min": c.get("typing_speed_min", 100),
            "typing_speed_max": c.get("typing_speed_max", 120),
            "typo_rate": c.get("typo_rate", 0),
            "max_contacts_per_round": c.get("max_contacts_per_round", 5),
            "poll_interval_ms": c.get("poll_interval_ms", 1000),
            "handle_threshold": c.get("handle_threshold", 8),
            "input_mode": c.get("input_mode", "mixed"),
            "mixed_threshold": c.get("mixed_threshold", 60),
            "reply_language": c.get("reply_language", "auto"),
            "english_paste_threshold": c.get("english_paste_threshold", 70),
            "max_chinese_reply_len": c.get("max_chinese_reply_len", 100),
            "max_english_reply_len": c.get("max_english_reply_len", 200),
            "enable_memory": c.get("enable_memory", True),
            "memory_max_context": c.get("memory_max_context", 50),
            "memory_max_storage_gb": c.get("memory_max_storage_gb", 5.0),
            "product_recommend_enabled": c.get("product_recommend_enabled", False),
            "products": c.get("products", []),
            "auto_fetch_contact_id": c.get("auto_fetch_contact_id", False),
            "opencv_bubble_enabled": c.get("opencv_bubble_enabled", True),
            "contact_id_screenshot_enabled": c.get("contact_id_screenshot_enabled", True),
            "chat_button_fallback": c.get("chat_button_fallback", True),
            "enable_group_reply": c.get("enable_group_reply", True),
            "my_display_name": c.get("my_display_name", ""),
            "group_reply_rate": c.get("group_reply_rate", 1),
            "group_reply_mode": c.get("group_reply_mode", "smart"),
            "group_reply_whitelist": c.get("group_reply_whitelist", []),
            "group_reply_at_always": c.get("group_reply_at_always", True),
            "private_reply_whitelist": c.get("private_reply_whitelist", []),
            "recheck_after_reply": c.get("recheck_after_reply", True),
            "temperature": c.get("temperature", 0.5),
            "human_transfer": c.get("human_transfer", {}),
            "banned_words": c.get("banned_words", []),
            "banned_words_enabled": c.get("banned_words_enabled", False),
            "banned_words_mode": c.get("banned_words_mode", "exact"),
            "banned_words_action": c.get("banned_words_action", "star"),
            "dpi_scale": c.get("dpi_scale", "auto"),
        }

    @app.put("/api/config")
    async def update_config(update: ConfigUpdate):
        c = get_config()
        # === 空值保护：关键字符串字段为空时保留后端现有值 ===
        # 防止前端 DOM 未就绪时发送空值覆盖有效配置
        _SAFE_STR_KEYS = [
            "vision_provider", "vision_base_url", "vision_model",
            "chat_provider", "chat_base_url", "chat_model",
            "multimodal_provider", "multimodal_base_url", "multimodal_model",
            "input_mode", "reply_language", "group_reply_mode",
            "night_start", "night_end",
        ]

        def _safe_str(key, val):
            return val if val and val.strip() else c.get(key, DEFAULT_CONFIG.get(key, ""))

        c["vision_provider"] = _safe_str("vision_provider", update.vision_provider)
        c["vision_base_url"] = _safe_str("vision_base_url", update.vision_base_url)
        c["vision_api_key"] = update.vision_api_key  # api_key 允许为空（用户可能故意清空）
        c["vision_model"] = _safe_str("vision_model", update.vision_model)
        c["chat_provider"] = _safe_str("chat_provider", update.chat_provider)
        c["chat_base_url"] = _safe_str("chat_base_url", update.chat_base_url)
        c["chat_api_key"] = update.chat_api_key
        c["chat_model"] = _safe_str("chat_model", update.chat_model)
        c["model_mode"] = _safe_str("model_mode", update.model_mode)
        c["multimodal_provider"] = _safe_str("multimodal_provider", update.multimodal_provider)
        c["multimodal_base_url"] = _safe_str("multimodal_base_url", update.multimodal_base_url)
        c["multimodal_api_key"] = update.multimodal_api_key
        c["multimodal_model"] = _safe_str("multimodal_model", update.multimodal_model)
        c["system_prompt"] = update.system_prompt  # system_prompt 允许为空
        c["reply_rate"] = update.reply_rate; c["hourly_max"] = update.hourly_max; c["daily_max"] = update.daily_max
        c["night_mode"] = update.night_mode
        c["night_start"] = _safe_str("night_start", update.night_start)
        c["night_end"] = _safe_str("night_end", update.night_end)
        c["cooldown_after_reply"] = update.cooldown_after_reply
        c["typing_speed_min"] = update.typing_speed_min; c["typing_speed_max"] = update.typing_speed_max
        c["typo_rate"] = update.typo_rate; c["max_contacts_per_round"] = update.max_contacts_per_round
        c["poll_interval_ms"] = update.poll_interval_ms; c["handle_threshold"] = update.handle_threshold
        c["enable_memory"] = update.enable_memory; c["memory_max_context"] = update.memory_max_context
        c["memory_max_storage_gb"] = update.memory_max_storage_gb
        c["input_mode"] = _safe_str("input_mode", update.input_mode)
        c["mixed_threshold"] = update.mixed_threshold
        c["reply_language"] = _safe_str("reply_language", update.reply_language)
        c["english_paste_threshold"] = update.english_paste_threshold
        c["max_chinese_reply_len"] = update.max_chinese_reply_len
        c["max_english_reply_len"] = update.max_english_reply_len
        c["product_recommend_enabled"] = update.product_recommend_enabled
        c["products"] = update.products
        c["auto_fetch_contact_id"] = update.auto_fetch_contact_id
        c["opencv_bubble_enabled"] = update.opencv_bubble_enabled
        c["contact_id_screenshot_enabled"] = update.contact_id_screenshot_enabled
        c["recheck_after_reply"] = update.recheck_after_reply
        # 不再强制覆盖 enable_memory，让用户独立控制记忆开关
        # if update.recheck_after_reply:
        #     c["enable_memory"] = True
        c["temperature"] = update.temperature; c["chat_button_fallback"] = update.chat_button_fallback
        c["enable_group_reply"] = update.enable_group_reply; c["my_display_name"] = update.my_display_name
        c["group_reply_rate"] = update.group_reply_rate
        c["group_reply_mode"] = _safe_str("group_reply_mode", update.group_reply_mode)
        c["group_reply_whitelist"] = [w.strip() for w in (update.group_reply_whitelist or []) if w.strip()]
        c["group_reply_at_always"] = update.group_reply_at_always
        c["private_reply_whitelist"] = [w.strip() for w in (update.private_reply_whitelist or []) if w.strip()]
        c["banned_words"] = [w.strip() for w in (update.banned_words or []) if w.strip()]
        c["banned_words_enabled"] = update.banned_words_enabled
        c["banned_words_mode"] = getattr(update, "banned_words_mode", "exact") or "exact"
        c["banned_words_action"] = getattr(update, "banned_words_action", "star") or "star"
        if hasattr(update, "human_transfer") and update.human_transfer:
            ht = c.get("human_transfer", {}); ht.update(update.human_transfer); c["human_transfer"] = ht
        # DPI 缩放设置
        c["dpi_scale"] = getattr(update, "dpi_scale", "auto") or "auto"
        if G.window_helper:
            G.window_helper.set_dpi_scale_mode(c["dpi_scale"])
        set_max_storage_gb(update.memory_max_storage_gb)
        G.rate_limiter.hourly_max = update.hourly_max; G.rate_limiter.daily_max = update.daily_max
        G.rate_limiter.cooldown_seconds = update.cooldown_after_reply; G.rate_limiter.reply_rate = update.reply_rate
        G.rate_limiter.night_mode = update.night_mode; G.rate_limiter.night_start = update.night_start
        G.rate_limiter.night_end = update.night_end
        G.rate_limiter.update_base_limits(
            update.hourly_max, update.daily_max,
            update.cooldown_after_reply, update.reply_rate)
        G.monitor.poll_interval_ms = update.poll_interval_ms; G.monitor.handle_threshold = update.handle_threshold
        logger.info("配置已更新, chat_model=%s, vision_model=%s, cooldown=%ds, enable_group_reply=%s",
                    update.chat_model, update.vision_model, update.cooldown_after_reply, update.enable_group_reply)
        save_config()
        return {"message": "配置已更新", "status": "ok"}

    # ====== 授权代理路由 ======
    # Request 已从 fastapi 在模块顶层导入，Cython 编译时可正确解析
    from fastapi.responses import JSONResponse as _JR

    _auth_proxy_available = proxy_request is not None and is_allowed is not None
    if not _auth_proxy_available:
        logger.warning("auth_proxy 模块未找到，授权代理不可用")

    @app.api_route("/api/auth/proxy/{path:path}", methods=["GET", "POST", "OPTIONS"])
    async def auth_proxy_route(request: Request, path: str):
        """通用授权代理 — 前端所有授权请求走这一个接口"""
        if not _auth_proxy_available:
            return _JR(content={"code": -1, "detail": "Auth proxy not available"}, status_code=503)

        method = request.method
        api_path = f"/{path}"

        # OPTIONS 预检请求直接返回
        if method == "OPTIONS":
            return _JR(content={}, status_code=204)

        # 白名单检查
        if not is_allowed(method, api_path):
            return _JR(content={"code": -1, "detail": "Unauthorized path"}, status_code=403)

        # 转发请求
        body = await request.body() if method == "POST" else None
        headers = dict(request.headers)
        result = await proxy_request(method, api_path, headers=headers, body=body)
        return _JR(content=result["content"], status_code=result["status_code"])

    # ====== 前端首页路由 ======
    @app.get("/")
    async def serve_frontend():
        _frontend_dir = get_frontend_dir()
        index_path = os.path.join(_frontend_dir, "index.html")
        if os.path.isfile(index_path):
            return FileResponse(index_path, media_type="text/html", headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache", "Expires": "0",
            })
        return {"message": "Lin渊Claw 智能助手 后端运行中", "api_docs": "/docs"}

    # ====== 用户配置切换路由 ======
    @app.post("/api/switch-user")
    async def switch_user(payload: dict):
        """前端登录成功后调用，切换到该用户的配置"""
        user_id = payload.get("user_id", "")
        if not user_id:
            return {"ok": True, "message": "未指定用户，使用默认配置"}
        _switch_user_config(user_id)
        return {"ok": True, "message": f"已切换到用户 {user_id} 的配置"}

    @app.post("/api/logout-user")
    async def logout_user():
        """前端退出登录时调用，保存当前配置"""
        global _CURRENT_USER
        from config_manager import set_active_user
        if _CURRENT_USER:
            _save_current_user_config(_CURRENT_USER)
        _CURRENT_USER = ""
        set_active_user("")  # 清空 config_manager 中的活跃用户
        logger.info("用户已退出，配置已保存")
        return {"ok": True, "message": "已退出并保存配置"}

    # ====== 前端完整性校验路由 ======
    @app.get("/api/integrity/check")
    async def integrity_check():
        """返回前端关键文件的预期哈希（供 Electron 主进程校验）

        后端作为数据权威，知道正确的前端文件内容。
        Electron 主进程定期调用此接口，对比实际文件哈希，
        发现被篡改则自动用后端原始文件覆盖修复。
        """
        import hashlib as _hashlib
        frontend_dir = get_frontend_dir()
        result = {"code": 0, "files": {}}

        # 需要校验的前端关键文件
        _check_files = ["index.html"]
        # 加密后的 auth_client.enc 也需要校验
        enc_path = os.path.join(frontend_dir, "auth_client.enc")
        if os.path.isfile(enc_path):
            _check_files.append("auth_client.enc")

        for fname in _check_files:
            fpath = os.path.join(frontend_dir, fname)
            if os.path.isfile(fpath):
                with open(fpath, "rb") as f:
                    content = f.read()
                h = _hashlib.sha256(content).hexdigest()
                size = len(content)
                result["files"][fname] = {"sha256": h, "size": size}

        return result

    @app.get("/api/integrity/restore/{filename:path}")
    async def integrity_restore(filename: str):
        """从后端原始副本恢复被篡改的前端文件

        Electron 主进程发现文件被篡改时，从此接口下载正确内容覆盖。
        """
        # 安全检查：只允许恢复白名单中的前端文件
        _allowed_files = {"index.html", "auth_client.enc"}
        if filename not in _allowed_files:
            raise HTTPException(403, f"Not allowed to restore: {filename}")

        frontend_dir = get_frontend_dir()
        fpath = os.path.join(frontend_dir, filename)

        if not os.path.isfile(fpath):
            raise HTTPException(404, f"File not found: {filename}")

        with open(fpath, "rb") as f:
            content = f.read()

        return Response(
            content=content,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )


    # ====== DPI 缩放检测与设置 ======
    @app.get("/api/dpi-scale")
    async def get_dpi_scale(request: Request):
        """获取当前 DPI 缩放信息

        查询参数:
            fresh: 1=跳过缓存强制实时检测（用于新平台框选），不传=走缓存（微信日常用）

        返回:
            mode: 当前模式（"auto" 或具体数值如 "1.5"）
            detected: 自动检测到的缩放比例
            effective: 实际生效的缩放比例
        """
        fresh = request.query_params.get("fresh", "") == "1"
        if not G.window_helper:
            return {"code": 0, "mode": "auto", "detected": 1.0, "effective": 1.0}
        mode = G.window_helper.get_dpi_scale_mode()
        hwnd = G.window_helper.find_im_window()
        detected = G.window_helper._detect_dpi_scale(hwnd) if hwnd else 1.0
        effective = G.window_helper.get_dpi_scale(fresh=fresh)
        return {
            "code": 0,
            "mode": mode,
            "detected": round(detected, 2),
            "effective": round(effective, 2),
        }

    @app.put("/api/dpi-scale")
    async def set_dpi_scale(payload: dict):
        """设置 DPI 缩放模式

        Body: {"mode": "auto"} 或 {"mode": "1.5"}
        """
        mode = payload.get("mode", "auto")
        if mode != "auto":
            try:
                val = float(mode)
                if val < 0.5 or val > 5.0:
                    raise ValueError("out of range")
                mode = str(val)
            except (ValueError, TypeError):
                return {"code": -1, "message": f"无效的缩放值: {mode}"}

        c = get_config()
        c["dpi_scale"] = mode
        if G.window_helper:
            G.window_helper.set_dpi_scale_mode(mode)
        save_config()
        logger.info("DPI 缩放已设置: %s", mode)
        return {"code": 0, "message": "已设置", "mode": mode}

    # ====== 自定义窗口区域（可视化框选）======
    @app.get("/api/custom-regions")
    async def get_custom_regions():
        """获取自定义窗口区域配置"""
        c = get_config()
        regions = c.get("custom_window_regions", {})
        return {
            "code": 0,
            "regions": regions,
            "enabled": c.get("custom_regions_enabled", False),
            "base_size": c.get("custom_window_base"),
        }

    @app.put("/api/custom-regions")
    async def save_custom_regions(payload: dict):
        """保存自定义窗口区域配置

        Body: {
            "regions": {
                "contact_list": {"x": 68, "y": 41, "w": 163, "h": 563},
                "chat_area": {"x": 236, "y": 31, "w": 517, "h": 461},
                ...
            },
            "window_class": "Qt51514QWindowIcon",
            "enabled": true
        }
        坐标为相对于窗口左上角的偏移量
        """
        regions = payload.get("regions", {})
        window_class = payload.get("window_class", "")
        window_title = payload.get("window_title", "")
        enabled = payload.get("enabled", True)
        base_size = payload.get("base_size")
        # 是否只更新 regions（不覆盖窗口标识配置）
        regions_only = payload.get("regions_only", False)

        c = get_config()
        c["custom_window_regions"] = regions
        c["custom_regions_enabled"] = enabled
        if base_size:
            c["custom_window_base"] = base_size
        if not regions_only:
            # 完整保存：同时更新窗口标识
            c["custom_window_class"] = window_class
            c["custom_window_title"] = window_title

        # 应用到 WindowHelper
        if G.window_helper:
            if enabled and regions:
                G.window_helper.set_custom_regions(regions, base_size or c.get("custom_window_base"))
                # 只有完整保存且传了窗口标识才设置 custom_window，避免清 DPI 缓存
                if not regions_only and (window_class or window_title):
                    G.window_helper.set_custom_window(
                        class_name=window_class if window_class else None,
                        title=window_title if window_title else None
                    )
            else:
                G.window_helper.set_custom_regions(None)
                G.window_helper.set_custom_window(None, None)

        save_config()
        logger.info("自定义窗口区域已保存: %d 个区域, class=%s, title=%s, 启用=%s",
                    len(regions), window_class, window_title, enabled)
        return {"code": 0, "message": "已保存"}

    @app.delete("/api/custom-regions")
    async def clear_custom_regions():
        """清除自定义窗口区域配置"""
        c = get_config()
        c["custom_window_regions"] = {}
        c["custom_window_class"] = ""
        c["custom_window_title"] = ""
        c["custom_window_base"] = None
        c["custom_regions_enabled"] = False
        if G.window_helper:
            G.window_helper.set_custom_regions(None)
            G.window_helper.set_custom_window(None, None)
        save_config()
        logger.info("自定义窗口区域已清除")
        return {"code": 0, "message": "已清除"}

    @app.put("/api/custom-window")
    async def set_custom_window_only(payload: dict):
        """只设置自定义窗口标识（不修改 regions）。

        用于 get-dpi-scale 时临时设置窗口标识让后端能找到窗口，
        不污染已有的 custom_window_regions。
        """
        c = get_config()
        window_class = payload.get("window_class", "")
        window_title = payload.get("window_title", "")

        c["custom_window_class"] = window_class
        c["custom_window_title"] = window_title

        if G.window_helper:
            G.window_helper.set_custom_window(
                class_name=window_class if window_class else None,
                title=window_title if window_title else None
            )

        save_config()
        logger.info("自定义窗口标识已设置: class=%s, title=%s", window_class, window_title)
        return {"code": 0, "message": "已设置"}


def get_frontend_dir():
    """获取前端静态文件目录"""
    import os
    import sys
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后：frontend/ 在 _internal/ 下（sys._MEIPASS 指向此目录）
        _base = getattr(sys, '_MEIPASS', None) or os.path.dirname(sys.executable)
        return os.path.join(_base, 'frontend')
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'frontend')
