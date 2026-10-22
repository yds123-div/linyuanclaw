# -*- coding: utf-8 -*-
"""
转人工检测模块

功能：
1. 关键词触发：用户消息包含预设关键词时触发转人工
2. AI 情绪分析：调用文本模型分析用户消息情绪，识别愤怒、强烈要求退款退货等场景
3. 提示音：触发转人工时播放系统提示音提醒操作员
4. 冷却机制：同一联系人短时间内不重复触发
5. 转人工记录：记录每次触发的原因、时间和联系人
"""
import json
import logging
import os
import ssl
import threading
import time
import winsound
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from urllib import request, error

def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl._create_unverified_context()

logger = logging.getLogger("human_transfer")

# 数据存储（统一使用 %APPDATA%/LinYuanClaw/data）
from config_manager import get_user_data_dir, get_user_config_dir

_DATA_DIR = get_user_data_dir()
_TRANSFER_LOG_FILE = _DATA_DIR / "human_transfer_log.json"
_LOCK = threading.RLock()
_TRANSFER_LOG: List[dict] = []

# 冷却机制
_cooldowns: Dict[str, float] = {}  # {contact: cooldown_end_timestamp}

# 提示音资源目录
_SOUND_DIR = get_user_config_dir() / "sounds"


def _ensure_data_dir():
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_log():
    """加载转人工记录"""
    global _TRANSFER_LOG
    _ensure_data_dir()
    if _TRANSFER_LOG_FILE.exists():
        try:
            data = json.loads(_TRANSFER_LOG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                _TRANSFER_LOG = data
                logger.info("已加载转人工记录，数量: %d", len(_TRANSFER_LOG))
        except Exception as exc:
            logger.warning("加载转人工记录失败: %s", exc)


def _save_log():
    """保存转人工记录"""
    _ensure_data_dir()
    try:
        with _LOCK:
            _TRANSFER_LOG_FILE.write_text(
                json.dumps(_TRANSFER_LOG, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
    except Exception as exc:
        logger.warning("保存转人工记录失败: %s", exc)


def get_transfer_log(limit: int = 50, contact: str = "") -> List[dict]:
    """获取转人工记录"""
    with _LOCK:
        logs = list(_TRANSFER_LOG)
    if contact:
        logs = [l for l in logs if l.get("contact") == contact]
    return logs[-limit:]


def clear_transfer_log():
    """清空转人工记录"""
    global _TRANSFER_LOG
    with _LOCK:
        _TRANSFER_LOG = []
    _save_log()
    logger.info("转人工记录已清空")


# ==================== 关键词检测 ====================

# 内置默认关键词（涵盖退款退货、投诉、转人工、找老板等场景）
DEFAULT_KEYWORDS = [
    "转人工", "人工客服", "真人", "人工服务",
    "退款", "退货", "退钱", "退款退货",
    "投诉", "举报", "差评", "差评你们",
    "你们老板", "找你们领导", "找经理", "找负责人",
    "不解决了", "不处理", "不给退", "骗人",
    "什么破服务", "什么破东西", "垃圾", "骗子",
    "工商", "12315", "消费者协会", "维权",
    "律师", "法院", "起诉", "曝光",
]


def check_keywords(messages: List[dict], keywords: List[str] = None) -> Optional[str]:
    """
    关键词触发检测：检查消息中是否包含转人工关键词

    参数:
        messages: 消息列表
        keywords: 自定义关键词列表，None 使用默认关键词

    返回:
        命中的关键词（字符串），未命中返回 None
    """
    if not messages:
        return None

    kw_list = keywords or DEFAULT_KEYWORDS
    if not kw_list:
        return None

    # 只检查对方消息（role == "other"），且只看最近3条
    recent_other = [m for m in messages[-5:] if m.get("role") == "other"]
    if not recent_other:
        return None

    for msg in reversed(recent_other):
        content = str(msg.get("content", "")).strip()
        if not content:
            continue
        for kw in kw_list:
            kw = kw.strip()
            if not kw:
                continue
            if kw.lower() in content.lower():
                logger.info("关键词命中: 「%s」在消息「%s」中", kw, content[:50])
                return kw

    return None


# ==================== AI 情绪分析 ====================

_SENTIMENT_PROMPT = """你是一个客户情绪分析专家。请分析以下聊天消息中客户的情绪状态。

判断是否应该转接人工客服，考虑以下情况：
1. 客户非常愤怒、情绪激动、使用侮辱性语言
2. 客户强烈要求退款、退货、赔偿
3. 客户威胁要投诉、举报、曝光、起诉
4. 客户多次表达不满但问题未解决
5. 客户明确要求找更高层级的人（老板、经理）
6. 客户的语气非常急躁、不耐烦

注意：
- 普通的询问、闲聊、正常的产品咨询不算需要转人工
- 偶尔的轻微不满（如"有点慢"、"不太行"）也不需要转人工
- 只有当客户的情绪明显超出正常范围，或者有强烈的特殊诉求时才需要转人工

请严格按以下 JSON 格式返回：
{"need_transfer": true/false, "reason": "简短原因说明", "emotion": "angry/frustrated/anxious/normal/happy", "intensity": 1-10}

以下是客户的消息：
"""


def check_ai_sentiment(
    messages: List[dict],
    api_key: str = "",
    model: str = "",
    base_url: str = "",
) -> Optional[dict]:
    """
    AI 情绪分析检测

    参数:
        messages: 消息列表
        api_key: 文本模型 API Key
        model: 文本模型名
        base_url: 文本模型 API 地址

    返回:
        {"need_transfer": bool, "reason": str, "emotion": str, "intensity": int} 或 None
    """
    if not api_key or not messages:
        return None

    # 只取对方最近消息（最多5条）
    other_msgs = [m for m in messages[-8:] if m.get("role") == "other"]
    if not other_msgs:
        return None

    msg_text = "\n".join([
        f"{'[' + str(m.get('sender', '')) + '] ' if m.get('sender') else ''}{m.get('content', '')}"
        for m in other_msgs
    ])

    if not msg_text.strip():
        return None

    payload = {
        "model": model or "deepseek-chat",
        "messages": [
            {"role": "system", "content": _SENTIMENT_PROMPT.strip()},
            {"role": "user", "content": msg_text},
        ],
        "temperature": 0.1,
        "max_tokens": 200,
    }

    try:
        req = request.Request(
            base_url or "https://api.deepseek.com/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with request.urlopen(req, timeout=10, context=_ssl_ctx()) as resp:
            body = resp.read().decode("utf-8")

        data = json.loads(body)
        ai_text = data["choices"][0]["message"]["content"].strip()

        # 解析 JSON
        ai_text = ai_text.strip()
        # 清理可能的 markdown 包裹
        if ai_text.startswith("```"):
            ai_text = ai_text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
            ai_text = ai_text.strip("json").strip()

        result = json.loads(ai_text)

        if result.get("need_transfer") and result.get("intensity", 0) >= 7:
            logger.info(
                "AI情绪分析触发转人工: emotion=%s, intensity=%d, reason=%s",
                result.get("emotion"), result.get("intensity"), result.get("reason", "")[:50]
            )
            return result

        logger.debug(
            "AI情绪分析结果: emotion=%s, intensity=%d, need_transfer=%s",
            result.get("emotion"), result.get("intensity"), result.get("need_transfer")
        )
        return None

    except json.JSONDecodeError as e:
        logger.warning("AI情绪分析返回格式解析失败: %s, text=%s", e, ai_text[:100] if 'ai_text' in dir() else "")
        return None
    except Exception as e:
        logger.warning("AI情绪分析调用失败: %s", e)
        return None


# ==================== 冷却机制 ====================

def _check_cooldown(contact: str, cooldown_seconds: int = 300) -> bool:
    """
    检查联系人是否在冷却期内

    返回 True 表示在冷却期（不应触发），False 表示可以触发
    """
    if not contact:
        return False
    now = time.time()
    if contact in _cooldowns:
        if now < _cooldowns[contact]:
            return True
        else:
            del _cooldowns[contact]
    return False


def _set_cooldown(contact: str, cooldown_seconds: int = 300):
    """设置冷却期"""
    if contact:
        _cooldowns[contact] = time.time() + cooldown_seconds


# ==================== 提示音 ====================

def play_alert_sound(sound_file: str = "", sound_enabled: bool = True):
    """
    播放转人工提示音

    参数:
        sound_file: 自定义音频文件路径（.wav），空字符串使用系统提示音
        sound_enabled: 是否启用提示音
    """
    if not sound_enabled:
        return

    def _play():
        try:
            if sound_file and os.path.exists(sound_file):
                # 播放自定义音频（同步，在子线程中执行不影响主流程）
                winsound.PlaySound(sound_file, winsound.SND_FILENAME)
                logger.info("播放自定义提示音: %s", sound_file)
            else:
                # Windows 系统提示音：连续3声
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                time.sleep(0.3)
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                time.sleep(0.3)
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                logger.info("播放系统提示音 (3声)")
        except Exception as e:
            logger.warning("播放提示音失败: %s", e)

    # 在子线程中播放，不阻塞主流程
    threading.Thread(target=_play, daemon=True).start()


# ==================== 核心检测入口 ====================

def check_need_transfer(
    messages: List[dict],
    contact_name: str = "",
    config: dict = None,
) -> Optional[dict]:
    """
    综合判断是否需要转人工

    参数:
        messages: 消息列表
        contact_name: 联系人名称
        config: 配置字典

    返回:
        {
            "trigger": "keyword" | "ai_sentiment",
            "reason": "触发原因",
            "contact": "联系人名称",
            "time": "触发时间",
            "details": {...}  # 关键词或AI分析的详细信息
        }
        不需要转人工返回 None
    """
    global _TRANSFER_LOG  # Cython 需要 global 声明
    if not config:
        config = {}

    ht_config = config.get("human_transfer", {})
    if not ht_config.get("enabled", False):
        return None  # 转人工功能未开启

    if not messages:
        return None

    cooldown_seconds = ht_config.get("cooldown_seconds", 300)
    if _check_cooldown(contact_name, cooldown_seconds):
        return None  # 冷却期内

    result = None

    # 1. 关键词检测
    if ht_config.get("keyword_enabled", True):
        custom_keywords = ht_config.get("keywords", [])
        # 如果自定义关键词为空，使用默认关键词
        keywords = custom_keywords if custom_keywords else DEFAULT_KEYWORDS
        hit_kw = check_keywords(messages, keywords)
        if hit_kw:
            result = {
                "trigger": "keyword",
                "reason": f"关键词触发: 「{hit_kw}」",
                "contact": contact_name,
                "time": datetime.now().isoformat(timespec="seconds"),
                "details": {"keyword": hit_kw},
            }

    # 2. AI 情绪分析（仅在关键词未触发时执行，避免重复消耗 token）
    if not result and ht_config.get("ai_sentiment_enabled", False):
        from core.app_helpers import get_active_model_config
        _chat_key, _chat_model, _chat_url = get_active_model_config(config, "chat")
        ai_result = check_ai_sentiment(
            messages,
            api_key=_chat_key,
            model=_chat_model,
            base_url=_chat_url,
        )
        if ai_result:
            result = {
                "trigger": "ai_sentiment",
                "reason": ai_result.get("reason", "AI检测到需要转人工"),
                "contact": contact_name,
                "time": datetime.now().isoformat(timespec="seconds"),
                "details": ai_result,
            }

    # 3. 记录和通知
    if result:
        _set_cooldown(contact_name, cooldown_seconds)

        # 保存记录
        with _LOCK:
            _TRANSFER_LOG.append(result)
            # 只保留最近200条记录
            if len(_TRANSFER_LOG) > 200:
                _TRANSFER_LOG = _TRANSFER_LOG[-200:]
        _save_log()

        # 播放提示音
        play_alert_sound(
            sound_file=ht_config.get("sound_file", ""),
            sound_enabled=ht_config.get("sound_enabled", True),
        )

        logger.warning(
            "转人工触发! 联系人: %s, 方式: %s, 原因: %s",
            contact_name, result["trigger"], result["reason"]
        )

    return result


# 启动时加载记录
_load_log()
