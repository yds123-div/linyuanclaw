# -*- coding: utf-8 -*-
"""
Lin渊Claw - 应用初始化模块（配置加载、组件创建、日志、缓存清理）
Cython 编译后为 .pyd，防止反编译暴露初始化逻辑。
"""
import os
import sys
import shutil
import logging
from logging.handlers import RotatingFileHandler


# ==================== 默认配置（供 init_config 和 routes_core 共享）====================
DEFAULT_CONFIG = {
    "vision_provider": "tencent",
    "vision_base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
    "vision_api_key": "", "vision_model": "hunyuan-vision",
    "chat_provider": "tencent",
    "chat_base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
    "chat_api_key": "", "chat_model": "hunyuan-pro",
    "model_mode": "separate",
    "multimodal_provider": "qwen",
    "multimodal_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    "multimodal_api_key": "", "multimodal_model": "qwen-vl-max",
    "system_prompt": "", "reply_rate": 1,
    "hourly_max": 50, "daily_max": 300,     "night_mode": False,
    "night_start": "23:00", "night_end": "08:00",
    "cooldown_after_reply": 0, "typing_speed_min": 100, "typing_speed_max": 120,
    "typo_rate": 0, "max_contacts_per_round": 5,
    "poll_interval_ms": 1000, "handle_threshold": 8, "python_port": 9527,
    "lan_access_enabled": False,  # 是否允许同一局域网内的手机访问（重启生效）
    "auto_launch": True,  # 打包版是否开机自启（Electron 读取，false 可关闭）
    "enable_memory": True, "memory_max_context": 50, "memory_max_storage_gb": 5.0,
    # ====== 上下文 / 长期记忆（P0/P1）======
    "context_max_messages": 50,
    "context_state_enabled": True,
    "context_state_update_every": 3,
    "context_char_budget": 0,           # 0 = 不限制；>0 时按字符预算从最旧截断
    "context_rhythm_from_code": False,  # 连续追问/话题重复改由代码统计
    "unified_history_boundary": False,  # 全模态路径注入“历史/截图分界”
    "context_fact_guard": False,        # 发送前与账本 explicit 事实做冲突检查
    "stage_gate_enabled": True,
    "ai_suspicion_handoff": True,
    # ====== 回合链路追踪（本地 SQLite，默认常开）======
    "trace_enabled": True, "trace_retention_days": 30, "trace_max_mb": 500,
    "input_mode": "mixed", "reply_language": "auto",
    "english_paste_threshold": 70, "max_chinese_reply_len": 100, "max_english_reply_len": 200,
    "product_recommend_enabled": False, "products": [],
    # ====== 恋爱话术库参考（凭据见 config/script_lookup.json，不入库）======
    "script_lookup_enabled": False,
    "script_lookup_max_results": 3,
    "script_lookup_min_score": 0.85,
    "script_lookup_score_enabled": True,
    "script_lookup_score_model": "",
    "script_lookup_score_timeout": 25,
    "script_lookup_timeout": 5,
    "script_lookup_apply_group": False,
    "script_lookup_cache_ttl": 300,
    "script_lookup_mentor_enabled": True,
    "script_lookup_mentor_modus_id": 14,
    "auto_fetch_contact_id": False,
    "recheck_after_reply": True, "temperature": 0.5,
    "chat_button_fallback": True, "enable_group_reply": True,
    "dpi_scale": "auto",  # DPI 缩放模式：auto=自动检测, 1.0/1.25/1.5/1.75/2.0=手动指定
    # 网页平台发送（Soul 等 Chromium 窗口）：鼠标右键粘贴 + 发送按钮 + 像素校验
    "web_send_verify": True,
    "verify_diff_threshold": 0.01,
    "verify_retry": 1,
    "web_paste_menu_dx": 39,
    "web_paste_menu_dy": -305,
    "web_send_button_offset": 44,
    "custom_window_regions": {},  # 自定义窗口区域（可视化框选）— 兼容旧版，新版用 platforms
    "custom_window_class": "",    # 框选时锁定的窗口类名 — 兼容旧版
    "custom_window_title": "",    # 框选时锁定的窗口标题 — 兼容旧版
    "custom_window_base": None,   # 框选时的窗口尺寸 {"w","h"} — 兼容旧版
    "custom_regions_enabled": False,  # 是否启用自定义区域 — 兼容旧版
    "opencv_bubble_enabled": True,   # OpenCV 气泡检测开关（默认打开）
    "contact_id_screenshot_enabled": True,  # 微信号识别截图区域开关（默认打开）
    # ====== 多平台适配配置 ======
    # 每个平台独立保存全套配置，切换平台时自动加载
    "active_platform": "微信",  # 当前激活的平台名称
    "platforms": {
        "微信": {
            "window": {
                "class": "",
                "title": "",
                "regions": {},  # 框选的区域配置
                "base_size": None,  # 框选时的窗口尺寸 {"w","h"}；运行中按比例缩放
                "enabled": False,
            },
            "message_detection": {
                "method": "handlecount",  # handlecount / unread_poll
                "threshold": 8,
                "interval_ms": 1000,
                "poll_interval_ms": 10000,  # unread_poll 的轮询间隔
            },
            "unread_detection": {
                "enabled": True,
                "color_h_min": 0, "color_h_max": 20,
                "color_s_min": 100, "color_s_max": 255,
                "color_v_min": 100, "color_v_max": 255,
                "min_radius": 5,
                # 网页平台可选：radius_min/radius_max/aspect_min/area_min/area_max
            },
            "message_recognition": {
                "method": "opencv",  # opencv / raw_vision
                "opencv_crop_params": {},
                "opencv_line_params": {},
            },
            "send_reply": {
                "method": "enter",  # enter / button_click
            },
            "rate_limits": {},  # 可选：覆盖全局 hourly_max/daily_max/reply_rate/cooldown_after_reply
        }
    },
    "my_display_name": "", "group_reply_rate": 1, "group_reply_mode": "smart",
    "group_reply_whitelist": [], "group_reply_at_always": True,
    "private_reply_whitelist": [], "human_transfer": {
        "enabled": False, "keyword_enabled": True, "keywords": [],
        "ai_sentiment_enabled": False, "cooldown_seconds": 300,
        "sound_enabled": True, "sound_file": "",
    },
}


def _clean_stale_caches():
    """清理 __pycache__ 和 .pyc 缓存文件"""
    base = os.path.dirname(os.path.abspath(__file__))
    for root, dirs, files in os.walk(base):
        # 不清理 dist 目录（打包产物）
        if 'dist' in root.split(os.sep):
            continue
        # 清理 __pycache__
        if '__pycache__' in dirs:
            cache_dir = os.path.join(root, '__pycache__')
            try:
                shutil.rmtree(cache_dir)
            except Exception:
                pass
        # 清理 .pyc 文件
        for f in files:
            if f.endswith('.pyc'):
                try:
                    os.remove(os.path.join(root, f))
                except Exception:
                    pass


def setup_logging():
    """配置日志系统，返回 logger 实例"""
    # 创建日志目录
    if getattr(sys, 'frozen', False):
        # PyInstaller: sys.executable 在 _internal 同级目录
        log_dir = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), 'logs')
    else:
        log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs')
    os.makedirs(log_dir, exist_ok=True)

    # 配置根日志
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        handlers=[
            logging.StreamHandler(),
        ]
    )

    logger = logging.getLogger("main")
    # 文件日志（轮转，10MB，5 份备份）
    try:
        fh = RotatingFileHandler(
            os.path.join(log_dir, 'app.log'),
            maxBytes=10*1024*1024, backupCount=5, encoding='utf-8'
        )
        fh.setLevel(logging.DEBUG)  # 临时改为 DEBUG，诊断完成后再恢复 WARNING
        fh.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
        logging.getLogger().addHandler(fh)
    except Exception:
        pass

    return logger


def init_config():
    """加载配置文件，合并默认值，返回 config dict"""
    from config_manager import load_config, get_config, save_config
    from ai.chat_memory import set_max_storage_gb

    if getattr(sys, 'frozen', False):
        # PyInstaller: sys._MEIPASS 指向 _internal/ 目录
        _meipass = getattr(sys, '_MEIPASS', None) or os.path.dirname(sys.executable)
        config_path = os.path.join(_meipass, "config", "config.json")
    else:
        config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "config.json")

    load_config(config_path)
    config = get_config()

    for k, v in DEFAULT_CONFIG.items():
        config.setdefault(k, v)
    set_max_storage_gb(config.get("memory_max_storage_gb", 5.0))
    save_config()

    return config


def init_components(config, logger):
    """创建并注入所有运行时组件到 core.globals，返回 rpa_executor 实例"""
    from detection.message_monitor import MessageMonitor
    from detection.red_dot_detector import RedDotDetector
    from detection.rate_limiter import RateLimiter
    from utils.window_helper import WindowHelper
    from rpa.executor import RPAExecutor
    from core.app_helpers import SpamTracker, BufferLogHandler
    import core.globals as G

    # 组件实例
    window_helper = WindowHelper()
    monitor = MessageMonitor(
        poll_interval_ms=config.get("poll_interval_ms", 1000),
        handle_threshold=config.get("handle_threshold", 8),
    )
    red_dot_detector = RedDotDetector()
    rate_limiter = RateLimiter(config)
    rpa_executor = RPAExecutor(window_helper)

    # 辅助工具
    spam_tracker = SpamTracker()
    buffer_handler = BufferLogHandler()
    buffer_handler.setLevel(logging.INFO)
    logger.addHandler(buffer_handler)
    logging.getLogger().addHandler(buffer_handler)

    # 注入共享状态
    G.window_helper = window_helper
    G.monitor = monitor
    G.red_dot_detector = red_dot_detector
    G.rate_limiter = rate_limiter
    G.rpa_executor = rpa_executor
    G.spam_tracker = spam_tracker
    G.logger = logger

    # 从配置恢复 DPI 缩放模式
    window_helper.set_dpi_scale_mode(config.get("dpi_scale", "auto"))

    # 从激活平台加载窗口配置（新版多平台配置优先，兼容旧版）
    active_platform = config.get("active_platform", "")
    platforms = config.get("platforms", {})
    _platform_window_loaded = False
    if active_platform and active_platform in platforms:
        platform_cfg = platforms[active_platform]
        window_cfg = platform_cfg.get("window", {})
        if window_cfg.get("enabled") and window_cfg.get("regions"):
            window_helper.set_custom_regions(
                window_cfg["regions"], window_cfg.get("base_size")
            )
            window_helper.set_custom_window(
                class_name=window_cfg.get("class") or None,
                title=window_cfg.get("title") or None
            )
            logger.info("从平台配置加载窗口适配: %s", active_platform)
            _platform_window_loaded = True
        # 从平台配置加载消息检测参数
        detection_cfg = platform_cfg.get("message_detection", {})
        if detection_cfg.get("threshold"):
            monitor.handle_threshold = detection_cfg["threshold"]
        if detection_cfg.get("interval_ms"):
            monitor.poll_interval_ms = detection_cfg["interval_ms"]
        monitor.set_detection_method(
            detection_cfg.get("method", "handlecount"),
            detection_cfg.get("poll_interval_ms", 10000),
        )
        # 平台级频率限制（网页平台可单独设得更保守）
        rate_limiter.apply_overrides(platform_cfg.get("rate_limits"))
    # 如果平台配置没加载到窗口适配，回退到旧版配置
    if not _platform_window_loaded and config.get("custom_regions_enabled", False) and config.get("custom_window_regions"):
        window_helper.set_custom_regions(
            config["custom_window_regions"], config.get("custom_window_base")
        )
        window_helper.set_custom_window(
            class_name=config.get("custom_window_class") or None,
            title=config.get("custom_window_title") or None
        )
        logger.info("从旧版配置加载窗口适配")

    # 停止检查回调（人工代发期间不受自动回复暂停影响）
    def _check_should_stop():
        return (not G.is_running) and (not getattr(G, "manual_send_active", False))
    rpa_executor.set_stop_check(_check_should_stop)

    return rpa_executor
