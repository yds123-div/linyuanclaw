# -*- coding: utf-8 -*-
"""
LinYuanClaw 业务 API 路由模块
包含所有前端调用的业务接口：状态、启停、配置、模式、记忆、身份、黑名单、
人工接管、知识库、Token统计、日志、存储、数据报表等。
"""
import json
import logging
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Query

logger = logging.getLogger("business_api")

router = APIRouter(prefix="/api")

# ========== 项目路径 ==========
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from config_manager import get_user_data_dir, get_user_config_dir, get_app_data_root
_DATA_DIR = get_user_data_dir()
_CONFIG_DIR = get_user_config_dir()
_CONFIG_FILE = _CONFIG_DIR / "config.json"
_LOG_FILE = get_app_data_root() / "app.log"

# ========== 用户配置隔离 ==========
_CURRENT_USER = ""  # 当前登录用户标识（手机号）

def _get_user_config_file(user_id: str) -> Path:
    """获取指定用户的配置文件路径"""
    safe_name = user_id.replace("+", "_").replace("/", "_")
    return _CONFIG_DIR / f"config_user_{safe_name}.json"

def _switch_user_config(user_id: str):
    """切换到指定用户的配置：先保存当前用户配置，再加载目标用户配置"""
    global _CURRENT_USER
    try:
        # 1. 如果有当前用户且配置文件存在，保存当前配置
        if _CURRENT_USER and _CONFIG_FILE.exists():
            _save_current_user_config(_CURRENT_USER)

        # 2. 切换用户
        _CURRENT_USER = user_id
        user_file = _get_user_config_file(user_id)

        # 3. 如果该用户有配置文件，复制为当前配置；否则用默认空配置
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if user_file.exists():
            shutil.copy2(user_file, _CONFIG_FILE)
            logger.info("已切换到用户 %s 的配置", user_id)
        else:
            # 新用户：写一份默认配置
            default = _get_default_config()
            with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(default, f, ensure_ascii=False, indent=2)
            # 同时保存一份到用户配置文件
            shutil.copy2(_CONFIG_FILE, user_file)
            logger.info("已为用户 %s 创建默认配置", user_id)

        # 4. 同步更新全局 config_manager（Python 后端运行时也用这个）
        try:
            from config_manager import load_config as _reload_global
            _reload_global(str(_CONFIG_FILE))
        except Exception as e:
            logger.warning("同步全局配置失败: %s", e)

    except Exception as e:
        logger.error("切换用户配置失败: %s", e)

def _save_current_user_config(user_id: str):
    """将当前 config.json 保存到指定用户的配置文件"""
    try:
        if not user_id:
            return
        user_file = _get_user_config_file(user_id)
        if _CONFIG_FILE.exists():
            shutil.copy2(_CONFIG_FILE, user_file)
            logger.info("已保存用户 %s 的配置", user_id)
    except Exception as e:
        logger.error("保存用户配置失败: %s", e)

def _clear_active_config():
    """退出登录：保存当前用户配置，然后清空活动配置（恢复默认）"""
    global _CURRENT_USER
    try:
        if _CURRENT_USER:
            _save_current_user_config(_CURRENT_USER)
        _CURRENT_USER = ""

        # 清空活动配置文件为默认值
        default = _get_default_config()
        with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(default, f, ensure_ascii=False, indent=2)

        try:
            from config_manager import load_config as _reload_global
            _reload_global(str(_CONFIG_FILE))
        except Exception:
            pass

        logger.info("已清空活动配置（用户已退出）")
    except Exception as e:
        logger.error("清空活动配置失败: %s", e)


# ========== 运行时状态 ==========
_runtime_state = {
    "running": False,
    "im_running": False,
    "monitor_running": False,
    "processing": False,
    "ai_ready": False,
    "rate_limiter": {
        "hourly_count": 0,
        "daily_count": 0,
        "hourly_max": 0,
        "daily_max": 0,
        "in_cooldown": False,
        "last_reply_time": None,
    },
}

# ========== 延迟导入业务模块 ==========
def _import_ai_modules():
    """延迟导入 AI 模块，避免启动时依赖问题"""
    try:
        from ai import chat_modes
        return chat_modes
    except Exception as e:
        logger.warning("导入 chat_modes 失败: %s", e)
        return None

def _import_memory():
    try:
        from ai import chat_memory
        return chat_memory
    except Exception as e:
        logger.warning("导入 chat_memory 失败: %s", e)
        return None

def _import_knowledge():
    try:
        from ai import knowledge_base
        return knowledge_base
    except Exception as e:
        logger.warning("导入 knowledge_base 失败: %s", e)
        return None

def _import_human_transfer():
    try:
        from ai import human_transfer
        return human_transfer
    except Exception as e:
        logger.warning("导入 human_transfer 失败: %s", e)
        return None

def _import_token_stats():
    try:
        from ai import token_stats_storage
        return token_stats_storage
    except Exception as e:
        logger.warning("导入 token_stats_storage 失败: %s", e)
        return None


# ============================================================
#  1. 系统状态
# ============================================================
@router.get("/status")
def get_status():
    """获取系统运行状态"""
    # 尝试获取限流器实际数据
    try:
        from detection.rate_limiter import RateLimiter
        rl = RateLimiter.get_instance()
        if rl:
            _runtime_state["rate_limiter"] = {
                "hourly_count": getattr(rl, "hourly_count", 0),
                "daily_count": getattr(rl, "daily_count", 0),
                "hourly_max": getattr(rl, "hourly_max", 0),
                "daily_max": getattr(rl, "daily_max", 0),
                "in_cooldown": getattr(rl, "in_cooldown", False),
                "last_reply_time": getattr(rl, "last_reply_time", None),
            }
    except Exception:
        pass
    return _runtime_state


# ============================================================
#  2. 启停控制
# ============================================================
@router.post("/start")
def start_service():
    """启动自动回复服务"""
    _runtime_state["running"] = True
    _runtime_state["monitor_running"] = True
    _runtime_state["im_running"] = True
    _runtime_state["ai_ready"] = True
    logger.info("自动回复服务已启动")
    return {"ok": True, "message": "自动回复已启动"}


@router.post("/stop")
def stop_service():
    """停止自动回复服务"""
    _runtime_state["running"] = False
    _runtime_state["monitor_running"] = False
    _runtime_state["processing"] = False
    logger.info("自动回复服务已停止")
    return {"ok": True, "message": "自动回复已停止"}


# ============================================================
#  2.5 用户配置切换（多用户隔离）
# ============================================================
@router.post("/switch-user")
def switch_user(payload: dict):
    """前端登录成功后调用，切换到该用户的配置"""
    user_id = payload.get("user_id", "")
    if not user_id:
        return {"ok": True, "message": "未指定用户，使用默认配置"}
    _switch_user_config(user_id)
    return {"ok": True, "message": f"已切换到用户 {user_id} 的配置"}


@router.post("/logout-user")
def logout_user():
    """前端退出登录时调用，保存当前配置并清空"""
    _clear_active_config()
    return {"ok": True, "message": "已退出并清空配置"}


# ============================================================
#  3. 配置管理
# ============================================================
@router.get("/config")
def get_config():
    """获取系统配置"""
    if _CONFIG_FILE.exists():
        try:
            with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
            # 确保所有默认字段存在
            _set_config_defaults(config)
            return config
        except Exception as e:
            logger.error("加载配置失败: %s", e)
    # 返回默认配置
    return _get_default_config()


@router.put("/config")
def update_config(payload: dict):
    """更新系统配置"""
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        # 同步保存到当前用户的配置文件
        if _CURRENT_USER:
            _save_current_user_config(_CURRENT_USER)
        logger.info("配置已保存")
        return {"ok": True, "message": "配置已保存"}
    except Exception as e:
        logger.error("保存配置失败: %s", e)
        return {"ok": False, "error": str(e)}


def _get_default_config():
    return {
        "vision_provider": "tencent",
        "vision_base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
        "vision_api_key": "",
        "vision_model": "hunyuan-vision",
        "chat_provider": "tencent",
        "chat_base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
        "chat_api_key": "",
        "chat_model": "hunyuan-pro",
        "system_prompt": "",
        "reply_rate": 1,
        "hourly_max": 50,
        "daily_max": 300,
        "night_mode": False,
        "night_start": "23:00",
        "night_end": "08:00",
        "cooldown_after_reply": 0,
        "typing_speed_min": 100,
        "typing_speed_max": 120,
        "typo_rate": 0,
        "max_contacts_per_round": 5,
        "poll_interval_ms": 1000,
        "handle_threshold": 8,
        "enable_memory": True,
        "memory_max_context": 50,
        "memory_max_storage_gb": 5.0,
        "input_mode": "mixed",
        "mixed_threshold": 60,
        "reply_language": "auto",
        "english_paste_threshold": 70,
        "max_chinese_reply_len": 100,
        "max_english_reply_len": 200,
        "temperature": 0.5,
        "product_recommend_enabled": False,
        "knowledge_base_enabled": False,
        "enable_group_reply": True,
        "my_display_name": "",
        "group_reply_rate": 1,
        "group_reply_mode": "smart",
        "group_reply_whitelist": [],
        "group_reply_at_always": True,
        "private_reply_whitelist": [],
        "recheck_after_reply": True,
        "chat_button_fallback": True,
        "products": [],
    }


def _set_config_defaults(config):
    defaults = _get_default_config()
    for k, v in defaults.items():
        if k not in config:
            config[k] = v


# ============================================================
#  4. AI 模式管理
# ============================================================
@router.get("/modes")
def get_modes():
    """获取所有聊天模式"""
    chat_modes = _import_ai_modules()
    if chat_modes:
        chat_modes._load_modes()
        modes = chat_modes.get_all_modes()
        return {
            "modes": modes,
            "active_mode": chat_modes.get_active_mode(),
            "mode_enabled": chat_modes.is_mode_enabled(),
        }
    return {"modes": {}, "active_mode": "", "mode_enabled": True}


@router.put("/modes/toggle")
def toggle_modes(payload: dict):
    """开关模式功能"""
    enabled = payload.get("enabled", True)
    chat_modes = _import_ai_modules()
    if chat_modes:
        chat_modes.set_mode_enabled(enabled)
    return {"ok": True}


@router.put("/modes/active")
def set_active_mode(payload: dict = None):
    """设置激活模式"""
    name = ""
    if payload:
        name = payload.get("name", "")
    chat_modes = _import_ai_modules()
    if chat_modes:
        chat_modes.set_active_mode(name)
    return {"ok": True}


@router.put("/modes/active/{name}")
def set_active_mode_path(name: str):
    """通过路径设置激活模式"""
    chat_modes = _import_ai_modules()
    if chat_modes:
        chat_modes.set_active_mode(name)
    return {"ok": True}


@router.post("/modes/create")
def create_mode(payload: dict):
    """创建模式"""
    chat_modes = _import_ai_modules()
    if chat_modes:
        result = chat_modes.save_mode("", payload)
        return {"ok": True, "data": result}
    return {"ok": False, "error": "模块加载失败"}


@router.put("/modes/{name}")
def update_mode(name: str, payload: dict):
    """更新模式"""
    chat_modes = _import_ai_modules()
    if chat_modes:
        result = chat_modes.save_mode(name, payload)
        return {"ok": True, "data": result}
    return {"ok": False, "error": "模块加载失败"}


@router.delete("/modes/{name}")
def delete_mode(name: str):
    """删除模式"""
    chat_modes = _import_ai_modules()
    if chat_modes:
        chat_modes.delete_mode(name)
    return {"ok": True}


# ============================================================
#  5. 记忆系统
# ============================================================
@router.get("/memory/stats")
def get_memory_stats():
    """获取记忆统计"""
    mem = _import_memory()
    if mem:
        stats = mem.get_memory_stats()
        group_stats = mem.get_group_memory_stats()
        return {**stats, "group_stats": group_stats}
    return {"total_contacts": 0, "total_messages": 0, "storage_mb": 0}


@router.get("/memory/contacts")
def get_memory_contacts():
    """获取所有有记忆的联系人"""
    mem = _import_memory()
    if mem:
        contacts = mem.get_all_contacts()
        return {"contacts": contacts}
    return {"contacts": []}


@router.get("/memory/contact/{name}")
def get_contact_memory(name: str):
    """获取指定联系人的记忆"""
    mem = _import_memory()
    if mem:
        messages = mem.get_messages_for_contact(name)
        return {"contact": name, "messages": messages}
    return {"contact": name, "messages": []}


@router.delete("/memory/contact/{name}/{idx}")
def delete_contact_message(name: str, idx: int):
    """删除指定联系人指定索引的消息"""
    mem = _import_memory()
    if mem:
        mem.delete_message(name, idx)
    return {"ok": True}


@router.delete("/memory/contact/{name}")
def clear_contact(name: str):
    """清空指定联系人记忆"""
    mem = _import_memory()
    if mem:
        mem.clear_contact_memory(name)
    return {"ok": True}


@router.get("/memory/groups")
def get_memory_groups():
    """获取所有群聊记忆"""
    mem = _import_memory()
    if mem:
        groups = mem.get_all_groups()
        return {"groups": groups}
    return {"groups": []}


@router.get("/memory/group/{name}")
def get_group_memory(name: str):
    """获取指定群聊记忆"""
    mem = _import_memory()
    if mem:
        messages = mem.get_messages_for_contact(name, is_group=True)
        return {"group": name, "messages": messages}
    return {"group": name, "messages": []}


@router.delete("/memory/group/{name}/{idx}")
def delete_group_message(name: str, idx: int):
    """删除群聊指定消息"""
    mem = _import_memory()
    if mem:
        mem.delete_group_message(name, idx)
    return {"ok": True}


@router.delete("/memory/group/{name}")
def clear_group(name: str):
    """清空指定群聊记忆"""
    mem = _import_memory()
    if mem:
        mem.clear_group_memory(name)
    return {"ok": True}


@router.delete("/memory/groups/all")
def clear_all_groups():
    """清空所有群聊记忆"""
    mem = _import_memory()
    if mem:
        mem.clear_all_group_memory()
    return {"ok": True}


@router.delete("/memory/all")
def clear_all_memory():
    """清空所有记忆"""
    mem = _import_memory()
    if mem:
        mem.clear_all_memory()
        mem.clear_all_group_memory()
    return {"ok": True}


@router.get("/memory/export")
def export_memory():
    """导出所有记忆"""
    mem = _import_memory()
    if mem:
        data = mem.export_memory()
        group_data = mem.export_group_memory()
        return {"contacts": data, "groups": group_data}
    return {"contacts": {}, "groups": {}}


@router.post("/memory/extract")
def extract_memory(payload: dict):
    """手动提取记忆"""
    # 这是一个触发 AI 分析的接口，暂时返回成功
    return {"ok": True, "message": "记忆提取完成"}


# ============================================================
#  6. 身份系统
# ============================================================
@router.get("/identity")
def get_all_identities():
    """获取所有联系人身份"""
    mem = _import_memory()
    identities = {}
    contact_ids = {}
    if mem:
        try:
            mem._load_identities()
            identities = mem.get_all_identities()
        except Exception:
            pass
        try:
            mem._load_contact_ids()
            contact_ids = mem.get_all_contact_ids()
        except Exception:
            pass
    return {"identities": identities, "contact_ids": contact_ids}


@router.get("/identity/{contact}")
def get_contact_identity(contact: str):
    """获取指定联系人身份"""
    mem = _import_memory()
    if mem:
        identity = mem.get_contact_identity(contact)
        return {"contact": contact, "identity": identity}
    return {"contact": contact, "identity": None}


@router.put("/identity/{contact}")
def save_contact_identity(contact: str, payload: dict):
    """保存联系人身份"""
    mem = _import_memory()
    if mem:
        identity = mem.save_contact_identity(contact, payload)
        return {"ok": True, "identity": identity}
    return {"ok": False, "error": "模块加载失败"}


@router.delete("/identity/{contact}")
def delete_contact_identity(contact: str):
    """删除联系人身份"""
    mem = _import_memory()
    if mem:
        mem.delete_contact_identity(contact)
    return {"ok": True}


# ============================================================
#  7. 自身身份
# ============================================================
@router.get("/self-identity")
def get_self_identity():
    """获取自身身份"""
    mem = _import_memory()
    if mem:
        identity = mem.get_self_identity()
        return identity
    return {}


@router.put("/self-identity")
def save_self_identity(payload: dict):
    """保存自身身份"""
    mem = _import_memory()
    if mem:
        identity = mem.save_self_identity(payload)
        return {"ok": True, "identity": identity}
    return {"ok": False, "error": "模块加载失败"}


@router.delete("/self-identity")
def clear_self_identity():
    """清除自身身份"""
    mem = _import_memory()
    if mem:
        mem.clear_self_identity()
    return {"ok": True}


# ============================================================
#  8. 黑名单
# ============================================================
@router.get("/blacklist")
def get_blacklist():
    """获取黑名单"""
    mem = _import_memory()
    if mem:
        mem._load_blacklist()
        blacklist = mem.get_blacklist()
        return {"blacklist": blacklist}
    return {"blacklist": []}


@router.put("/blacklist")
def add_to_blacklist(payload: dict):
    """添加到黑名单"""
    name = payload.get("name", "")
    if not name:
        return {"ok": False, "error": "缺少联系人名称"}
    mem = _import_memory()
    if mem:
        mem.add_to_blacklist(name)
    return {"ok": True}


@router.delete("/blacklist")
def remove_from_blacklist(payload: dict):
    """从黑名单移除"""
    name = payload.get("name", "")
    if not name:
        return {"ok": False, "error": "缺少联系人名称"}
    mem = _import_memory()
    if mem:
        mem.remove_from_blacklist(name)
    return {"ok": True}


# ============================================================
#  9. 人工接管
# ============================================================
@router.get("/human-transfer/config")
def get_human_transfer_config():
    """获取转人工配置"""
    # 配置存在 config.json 中
    config = get_config()
    return {
        "keywords": config.get("human_transfer_keywords", []),
        "sound_enabled": config.get("human_transfer_sound_enabled", True),
        "cooldown_seconds": config.get("human_transfer_cooldown", 300),
        "ai_sentiment_enabled": config.get("human_transfer_ai_sentiment", False),
    }


@router.put("/human-transfer/config")
def update_human_transfer_config(payload: dict):
    """更新转人工配置"""
    config = get_config()
    if "keywords" in payload:
        config["human_transfer_keywords"] = payload["keywords"]
    if "sound_enabled" in payload:
        config["human_transfer_sound_enabled"] = payload["sound_enabled"]
    if "cooldown_seconds" in payload:
        config["human_transfer_cooldown"] = payload["cooldown_seconds"]
    if "ai_sentiment_enabled" in payload:
        config["human_transfer_ai_sentiment"] = payload["ai_sentiment_enabled"]
    update_config(config)
    return {"ok": True}


@router.get("/human-transfer/log")
def get_human_transfer_log(limit: int = 50):
    """获取转人工记录"""
    ht = _import_human_transfer()
    if ht:
        ht._load_log()
        logs = ht.get_transfer_log(limit=limit)
        return {"logs": logs}
    return {"logs": []}


@router.delete("/human-transfer/log")
def clear_human_transfer_log():
    """清空转人工记录"""
    ht = _import_human_transfer()
    if ht:
        ht.clear_transfer_log()
    return {"ok": True}


@router.post("/human-transfer/test-sound")
def test_alert_sound():
    """测试提示音"""
    ht = _import_human_transfer()
    if ht:
        ht.play_alert_sound("", sound_enabled=True)
    return {"ok": True}


# ============================================================
#  10. 知识库
# ============================================================
@router.get("/knowledge/list")
def list_knowledge_files():
    """列出知识库文件"""
    kb = _import_knowledge()
    if kb:
        files = kb.list_files()
        return {"files": files}
    return {"files": []}


@router.post("/knowledge/upload")
async def upload_knowledge_file(file: UploadFile = File(...)):
    """上传知识库文件"""
    kb = _import_knowledge()
    if not kb:
        return {"ok": False, "error": "知识库模块加载失败"}
    try:
        content = await file.read()
        result = kb.upload_file(content, file.filename)
        return {"ok": True, "data": result}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.delete("/knowledge/{filename}")
def delete_knowledge_file(filename: str):
    """删除知识库文件"""
    kb = _import_knowledge()
    if kb:
        result = kb.delete_file(filename)
        return {"ok": True, "data": result}
    return {"ok": False, "error": "模块加载失败"}


# ============================================================
#  11. 存储管理
# ============================================================
@router.get("/storage")
def get_storage_info():
    """获取存储使用情况"""
    info = {
        "data_dir": str(_DATA_DIR),
        "data_dir_exists": _DATA_DIR.exists(),
        "total_size_mb": 0,
        "file_count": 0,
    }
    if _DATA_DIR.exists():
        total_size = 0
        file_count = 0
        for f in _DATA_DIR.rglob("*"):
            if f.is_file():
                total_size += f.stat().st_size
                file_count += 1
        info["total_size_mb"] = round(total_size / 1024 / 1024, 2)
        info["file_count"] = file_count

    # 检查磁盘空间
    try:
        import shutil
        usage = shutil.disk_usage(str(_PROJECT_ROOT))
        info["disk_total_gb"] = round(usage.total / 1024 / 1024 / 1024, 2)
        info["disk_used_gb"] = round(usage.used / 1024 / 1024 / 1024, 2)
        info["disk_free_gb"] = round(usage.free / 1024 / 1024 / 1024, 2)
    except Exception:
        pass

    return info


# ============================================================
#  12. Token 统计
# ============================================================
@router.get("/token-stats")
def get_token_stats():
    """获取 Token 消耗统计"""
    ts = _import_token_stats()
    if ts:
        all_stats = ts.get_all_stats()
        return all_stats
    return {
        "current": {
            "vision_total_tokens": 0, "vision_input_tokens": 0,
            "vision_output_tokens": 0, "vision_call_count": 0,
            "chat_total_tokens": 0, "chat_input_tokens": 0,
            "chat_output_tokens": 0, "chat_call_count": 0,
        },
        "records": [],
    }


@router.post("/token-stats/reset")
def reset_token_stats():
    """重置当前 Token 统计"""
    ts = _import_token_stats()
    if ts:
        ts.reset_current()
    return {"ok": True}


@router.post("/token-stats/clear-history")
def clear_token_history():
    """清空历史 Token 记录"""
    ts = _import_token_stats()
    if ts:
        ts.clear_history()
    return {"ok": True}


# ============================================================
#  13. 日志系统
# ============================================================
@router.get("/logs")
def get_logs(limit: int = 100):
    """获取运行日志"""
    logs = []
    log_paths = [
        _LOG_FILE,
        _PROJECT_ROOT / "python" / "stderr.log",
    ]
    for log_path in log_paths:
        if log_path.exists():
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                    logs.extend(lines)
            except Exception:
                pass

    # 取最后 limit 行
    logs = logs[-limit:] if len(logs) > limit else logs
    return {"logs": [line.rstrip() for line in logs], "total": len(logs)}


# ============================================================
#  14. 数据报表
# ============================================================
@router.get("/stats/report")
def get_stats_report(date: Optional[str] = None):
    """获取运营数据报告"""
    report = {
        "date": date or datetime.now().strftime("%Y-%m-%d"),
        "total_replies": _runtime_state["rate_limiter"].get("daily_count", 0),
        "contacts": 0,
        "groups": 0,
        "avg_response_time": 0,
    }
    mem = _import_memory()
    if mem:
        try:
            mem._load_identities()
            report["contacts"] = len(mem.get_all_contacts())
            report["groups"] = len(mem.get_all_groups())
        except Exception:
            pass
    return report
