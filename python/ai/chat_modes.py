# -*- coding: utf-8 -*-
"""
聊天模式管理模块。
支持多种预设/自定义聊天模式，每种模式可携带独立上下文信息，
AI 回复时自动注入当前激活模式的上下文。
"""
import json
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger("chat_modes")

from config_manager import get_user_data_dir

_DATA_DIR = get_user_data_dir()
_MODES_FILE = _DATA_DIR / "chat_modes.json"
_LOCK = threading.RLock()
_MODES: Dict[str, dict] = {}
_ACTIVE_MODE: str = ""  # 当前激活的模式名称，空=日常聊天（默认）
_MODE_ENABLED: bool = True  # 模式功能总开关，False=完全不使用模式

# 内置「恋爱军师」模式：启用后回复时加载内置恋爱军师提示词
_MENTOR_MODE = {
    "name": "恋爱军师",
    "description": "加载内置恋爱军师提示词，提升恋爱/暧昧聊天的回复质量",
    "system_prompt_addon": "恋爱聊天场景：真诚、自然、尊重边界，像真人一样回一句话。",
    "context": "",
    "enabled": True,
    "knowledge_files": [],
    "skill_enabled": True,
}


def _ensure_data_dir() -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_modes() -> None:
    """从 chat_modes.json 加载模式数据"""
    global _MODES, _ACTIVE_MODE, _MODE_ENABLED
    _ensure_data_dir()
    if not _MODES_FILE.exists():
        _init_default_modes()
        return
    try:
        data = json.loads(_MODES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if "modes" in data and isinstance(data["modes"], dict):
                _MODES = data["modes"]
                _ACTIVE_MODE = data.get("active_mode", "")
                _MODE_ENABLED = bool(data.get("mode_enabled", True))
            else:
                _MODES = data
                _ACTIVE_MODE = ""
                _MODE_ENABLED = True
            # 老配置文件没有内置「恋爱军师」模式时补上，不覆盖用户已有模式
            if "恋爱军师" not in _MODES:
                _MODES["恋爱军师"] = dict(_MENTOR_MODE)
                try:
                    _save_modes()
                except Exception as save_exc:
                    logger.warning("写入内置恋爱军师模式失败: %s", save_exc)
            logger.info("已加载聊天模式，数量: %d", len(_MODES))
    except Exception as exc:
        logger.warning("加载聊天模式失败: %s", exc)
        _init_default_modes()


def _init_default_modes() -> None:
    """初始化默认模式"""
    global _MODES, _ACTIVE_MODE, _MODE_ENABLED
    _MODES = {
        "日常聊天": {
            "name": "日常聊天",
            "description": "默认模式，像普通人一样和朋友聊天",
            "system_prompt_addon": "你和对方是朋友关系，语气轻松自然，可以适当开玩笑。",
            "context": "",
            "enabled": True,
            "knowledge_files": [],
        },
        "销售模式": {
            "name": "销售模式",
            "description": "产品销售场景，主动推荐产品、解答疑问",
            "system_prompt_addon": "你是一名专业的销售人员，主动了解客户需求，推荐合适的产品，语气热情但不强求。",
            "context": "",
            "enabled": True,
            "knowledge_files": [],
        },
        "客服模式": {
            "name": "客服模式",
            "description": "客户服务场景，礼貌专业地解决问题",
            "system_prompt_addon": "你是一名专业的客服人员，态度礼貌、耐心，先安抚客户情绪再解决问题，使用敬语。",
            "context": "",
            "enabled": True,
            "knowledge_files": [],
        },
        "恋爱军师": dict(_MENTOR_MODE),
    }
    _save_modes()


def _save_modes() -> None:
    """保存模式数据到 JSON 文件"""
    try:
        _ensure_data_dir()
        payload = {"modes": dict(_MODES), "active_mode": _ACTIVE_MODE, "mode_enabled": _MODE_ENABLED}
        _MODES_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except PermissionError as exc:
        logger.error("保存聊天模式失败（无写入权限）: %s", exc)
        raise
    except Exception as exc:
        logger.error("保存聊天模式失败: %s", exc)
        raise


def _set_active_mode(name: str) -> None:
    global _ACTIVE_MODE
    _ACTIVE_MODE = name if name in _MODES else ""


# ==================== 对外接口 ====================

def get_all_modes() -> Dict[str, dict]:
    """获取所有模式"""
    with _LOCK:
        return dict(_MODES)


def get_mode(name: str) -> Optional[dict]:
    """获取单个模式"""
    with _LOCK:
        m = _MODES.get(name)
        return dict(m) if m else None


def get_active_mode() -> str:
    """获取当前激活的模式名称"""
    return _ACTIVE_MODE


def is_mode_enabled() -> bool:
    """获取模式功能总开关状态"""
    return _MODE_ENABLED


def set_mode_enabled(enabled: bool) -> None:
    """设置模式功能总开关"""
    global _MODE_ENABLED
    _MODE_ENABLED = bool(enabled)
    _save_modes()
    logger.info("模式功能总开关: %s", "开启" if _MODE_ENABLED else "关闭")


def set_active_mode(name: str) -> None:
    """设置当前激活的模式"""
    _set_active_mode(name)
    _save_modes()
    logger.info("切换聊天模式: %s", name or "日常聊天(默认)")


def save_mode(old_name: str, mode_data: dict) -> Optional[dict]:
    """保存/更新模式，返回保存后的数据"""
    global _ACTIVE_MODE
    try:
        allowed = {"name", "description", "system_prompt_addon", "context", "enabled",
                   "knowledge_files", "skill_enabled"}
        cleaned = {}
        for key, value in mode_data.items():
            if key not in allowed:
                continue
            if key in ("enabled", "skill_enabled"):
                cleaned[key] = bool(value)
            elif key == "knowledge_files":
                if isinstance(value, list):
                    files = [str(item).strip() for item in value if str(item).strip()]
                elif isinstance(value, str) and value.strip():
                    files = [value.strip()]
                else:
                    files = []
                # 去重但保持顺序
                cleaned[key] = list(dict.fromkeys(files))
            else:
                cleaned[key] = str(value).strip()
        if not cleaned.get("name"):
            logger.warning("save_mode: 模式名称为空")
            return None

        new_name = cleaned["name"]
        logger.info("save_mode: 保存模式 '%s'（旧名: '%s'）", new_name, old_name or "(新建)")
        with _LOCK:
            if old_name and old_name != new_name and old_name in _MODES:
                del _MODES[old_name]
            _MODES[new_name] = cleaned
            if _ACTIVE_MODE == old_name:
                _ACTIVE_MODE = new_name
        _save_modes()
        logger.info("save_mode: 模式 '%s' 保存成功", new_name)
        return cleaned
    except Exception as exc:
        logger.error("save_mode 保存失败: %s", exc, exc_info=True)
        raise


def delete_mode(name: str) -> bool:
    """删除模式"""
    global _ACTIVE_MODE
    with _LOCK:
        if name not in _MODES:
            return False
        del _MODES[name]
        if _ACTIVE_MODE == name:
            _ACTIVE_MODE = ""
    _save_modes()
    return True


def build_mode_context() -> str:
    """构建当前激活模式的上下文文本。总开关关闭时返回空。"""
    if not _MODE_ENABLED or not _ACTIVE_MODE:
        return ""
    mode = get_mode(_ACTIVE_MODE)
    if not mode:
        return ""

    parts = []
    # 模式标识
    parts.append(f"【当前聊天模式：{_ACTIVE_MODE}】")
    if mode.get("description"):
        parts.append(f"模式说明：{mode['description']}")

    # 模式专属上下文（产品信息、参考资料等）
    ctx = mode.get("context", "").strip()
    if ctx:
        parts.append(f"以下是本模式的参考资料，请在回复时参考：\n{ctx}")

    if len(parts) <= 1:
        return ""
    return "\n".join(parts)


def get_active_knowledge_files() -> List[str]:
    """当前激活模式绑定的知识库文件；模式总开关关闭/未激活时返回空。"""
    if not _MODE_ENABLED or not _ACTIVE_MODE:
        return []
    mode = get_mode(_ACTIVE_MODE)
    if not mode:
        return []
    files = mode.get("knowledge_files") or []
    if isinstance(files, str):
        files = [files]
    return [str(f).strip() for f in files if str(f).strip()]


def get_mode_system_prompt_addon() -> str:
    """获取当前模式的 system prompt 附加内容。总开关关闭时返回空。"""
    if not _MODE_ENABLED or not _ACTIVE_MODE:
        return ""
    mode = get_mode(_ACTIVE_MODE)
    if not mode:
        return ""
    return mode.get("system_prompt_addon", "").strip()


def is_skill_enabled() -> bool:
    """当前激活模式是否启用恋爱军师技能。模式总开关关闭时返回 False。"""
    if not _MODE_ENABLED or not _ACTIVE_MODE:
        return False
    mode = get_mode(_ACTIVE_MODE)
    if not mode:
        return False
    return bool(mode.get("skill_enabled", False))


# 启动时加载
_load_modes()
