# -*- coding: utf-8 -*-
"""
轻量聊天上下文存储。
按联系人保存最近消息，用于生成更连贯的回复。
"""
import difflib
import json
import logging
import re
import shutil
import ssl
import threading
import time
import uuid
from collections import defaultdict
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

logger = logging.getLogger("memory")

from config_manager import get_user_data_dir

_DATA_DIR = get_user_data_dir()
_MEMORY_FILE = _DATA_DIR / "chat_memory.json"
_MEMORY_BACKUP = _DATA_DIR / "chat_memory.json.bak"
_MEMORY_DAILY_BACKUP = _DATA_DIR / "chat_memory.json.daily.bak"
_GROUP_MEMORY_FILE = _DATA_DIR / "group_memory.json"
_GROUP_MEMBER_COUNTS_FILE = _DATA_DIR / "group_member_counts.json"
_IDENTITY_FILE = _DATA_DIR / "contact_identities.json"
_SELF_IDENTITY_FILE = _DATA_DIR / "self_identity.json"
_BLACKLIST_FILE = _DATA_DIR / "contact_blacklist.json"
_CONTACT_IDS_FILE = _DATA_DIR / "contact_ids.json"
_LOCK = threading.RLock()
_MEMORY: Dict[str, List[dict]] = defaultdict(list)
_GROUP_MEMORY: Dict[str, List[dict]] = defaultdict(list)
_IDENTITIES: Dict[str, dict] = {}
_SELF_IDENTITY: dict = {}
_BLACKLIST: List[str] = []
_CONTACT_IDS: Dict[str, str] = {}
_GROUP_MEMBER_COUNTS: Dict[str, int] = {}
_MAX_STORAGE_GB = 5.0
_ESTIMATED_MESSAGE_BYTES = 1024
_LAST_SAVED_COUNT = 0
_BACKUP_COUNTS: Dict[str, int] = {}
_BACKUP_INTERVAL_SECONDS = 24 * 3600


def new_message_id() -> str:
    """稳定的消息锚点，供账本/摘要记录“覆盖到哪条消息”。"""
    return uuid.uuid4().hex[:16]


def _ensure_message_ids(memory: Dict[str, List[dict]]) -> int:
    """给旧数据补 id；返回补了多少条。幂等。"""
    changed = 0
    for messages in memory.values():
        for msg in messages:
            if isinstance(msg, dict) and not msg.get("id"):
                msg["id"] = new_message_id()
                changed += 1
    return changed


def _count_contacts(path: Path) -> int:
    """读取一个记忆文件里的联系人数量；不存在/损坏返回 0。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return len(data) if isinstance(data, dict) else 0
    except Exception:
        return 0


def _backup_contact_count(path: Path) -> int:
    key = str(path)
    if key not in _BACKUP_COUNTS:
        _BACKUP_COUNTS[key] = _count_contacts(path)
    return _BACKUP_COUNTS[key]


def _should_daily_backup(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime >= _BACKUP_INTERVAL_SECONDS
    except FileNotFoundError:
        return True
    except Exception:
        return True


def _backup_before_write(old_count: int, new_count: int) -> None:
    """写盘前保护旧文件：骤降时备份；平时每天一份。

    备份只在旧文件比现有备份更大时覆盖，避免用已经变小的文件冲掉好备份。
    """
    if not _MEMORY_FILE.exists() or old_count <= 0:
        return
    dropped = new_count < max(1, old_count * 0.5)
    targets = []
    if dropped:
        targets.append((_MEMORY_BACKUP, "骤降保护"))
    if dropped or _should_daily_backup(_MEMORY_DAILY_BACKUP):
        targets.append((_MEMORY_DAILY_BACKUP, "每日备份"))
    for path, reason in targets:
        if old_count <= _backup_contact_count(path):
            continue
        try:
            shutil.copy2(_MEMORY_FILE, path)
            _BACKUP_COUNTS[str(path)] = old_count
            logger.warning("聊天上下文备份 (%s): %s -> %s，%d 个联系人",
                           reason, _MEMORY_FILE, path, old_count)
        except Exception as exc:
            logger.warning("聊天上下文备份失败 (%s): %s", path, exc)


def _ensure_data_dir() -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


def set_max_storage_gb(value: float) -> None:
    global _MAX_STORAGE_GB
    try:
        parsed = float(value)
    except Exception:
        parsed = 1.0
    _MAX_STORAGE_GB = max(0.1, parsed)


def _max_messages_per_contact() -> int:
    total_bytes = int(_MAX_STORAGE_GB * 1024 * 1024 * 1024)
    with _LOCK:
        contact_count = max(10, len(_MEMORY) or 0)
    per_contact_bytes = max(total_bytes // contact_count, 10 * _ESTIMATED_MESSAGE_BYTES)
    return max(10, per_contact_bytes // _ESTIMATED_MESSAGE_BYTES)


def load_memory() -> None:
    global _MEMORY, _GROUP_MEMORY, _GROUP_MEMBER_COUNTS, _LAST_SAVED_COUNT
    _ensure_data_dir()
    if _MEMORY_FILE.exists():
        try:
            data = json.loads(_MEMORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _MEMORY = defaultdict(list, {k: list(v) for k, v in data.items()})
                logger.info("已加载聊天上下文，联系人数量: %d", len(_MEMORY))
        except Exception as exc:
            logger.warning("加载聊天上下文失败: %s", exc)
    if _GROUP_MEMORY_FILE.exists():
        try:
            data = json.loads(_GROUP_MEMORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _GROUP_MEMORY = defaultdict(list, {k: list(v) for k, v in data.items()})
                logger.info("已加载群聊记忆，群数量: %d", len(_GROUP_MEMORY))
        except Exception as exc:
            logger.warning("加载群聊记忆失败: %s", exc)
    if _GROUP_MEMBER_COUNTS_FILE.exists():
        try:
            data = json.loads(_GROUP_MEMBER_COUNTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _GROUP_MEMBER_COUNTS = {k: int(v) for k, v in data.items() if str(v).isdigit()}
                logger.info("已加载群人数缓存: %d 个群", len(_GROUP_MEMBER_COUNTS))
        except Exception as exc:
            logger.warning("加载群人数缓存失败: %s", exc)

    # 旧数据迁移：为消息补稳定 id（账本/摘要锚定依赖它）。
    migrated = _ensure_message_ids(_MEMORY) + _ensure_message_ids(_GROUP_MEMORY)
    _LAST_SAVED_COUNT = len(_MEMORY)
    if migrated:
        logger.info("已为 %d 条历史消息补充稳定 id", migrated)
        save_memory()
        save_group_memory()
    for backup_path, label in (
        (_MEMORY_BACKUP, "骤降备份"),
        (_MEMORY_DAILY_BACKUP, "每日备份"),
    ):
        backup_count = _backup_contact_count(backup_path)
        if backup_count > len(_MEMORY):
            logger.warning(
                "%s有 %d 个联系人，当前记忆只有 %d 个；如需恢复请检查 %s",
                label, backup_count, len(_MEMORY), backup_path)



def save_memory() -> None:
    global _LAST_SAVED_COUNT
    _ensure_data_dir()
    try:
        with _LOCK:
            # 深拷贝确保 json.dumps 期间数据不被其他线程修改
            payload = {k: list(v) for k, v in _MEMORY.items()}
        new_count = len(payload)
        _backup_before_write(_LAST_SAVED_COUNT, new_count)
        # 原子写入：先写临时文件，再重命名，避免进程中断导致文件损坏
        tmp_file = _MEMORY_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_MEMORY_FILE)
        _LAST_SAVED_COUNT = new_count
    except Exception as exc:
        logger.warning("保存聊天上下文失败: %s", exc)



def save_group_memory() -> None:
    _ensure_data_dir()
    try:
        with _LOCK:
            payload = {k: list(v) for k, v in _GROUP_MEMORY.items()}
        tmp_file = _GROUP_MEMORY_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_GROUP_MEMORY_FILE)
    except Exception as exc:
        logger.warning("保存群聊记忆失败: %s", exc)


def save_group_member_counts() -> None:
    _ensure_data_dir()
    try:
        tmp_file = _GROUP_MEMBER_COUNTS_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(
            json.dumps(_GROUP_MEMBER_COUNTS, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_GROUP_MEMBER_COUNTS_FILE)
    except Exception as exc:
        logger.warning("保存群人数缓存失败: %s", exc)


# ==================== 群人数缓存 ====================


def get_group_member_count(group_name: str) -> int:
    """获取缓存的真实群人数，未缓存返回 0"""
    return _GROUP_MEMBER_COUNTS.get(group_name, 0)


def set_group_member_count(group_name: str, count: int) -> None:
    """更新群的真实人数（从 OCR 括号提取）并持久化"""
    if count > 0:
        _GROUP_MEMBER_COUNTS[group_name] = count
        save_group_member_counts()
        logger.debug("群人数已缓存: %s → %d 人", group_name, count)



def add_message(contact: str, role: str, content: str,
                sender: Optional[str] = None, mark_replied: bool = False,
                dedup_limit: int = 50, source: Optional[str] = None) -> None:
    if not contact or not content:
        return
    
    # 去重：只对对方消息去重，自己回复的永远保存，范围与 memory_max_context 同步
    if role != "self":
        with _LOCK:
            recent = _MEMORY.get(contact, [])[-dedup_limit:]
            for msg in recent:
                if msg.get("content") == str(content) and msg.get("role") == role:
                    # 命中重复，但需要更新 replied 标记
                    if mark_replied and not msg.get("replied"):
                        msg["replied"] = True
                        logger.debug("更新已有消息的 replied 标记: %s...", content[:30])
                        save_memory()
                    return

    item = {
        "id": new_message_id(),
        "role": role,
        "content": str(content),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    if sender:
        item["sender"] = sender
    if mark_replied:
        item["replied"] = True
    with _LOCK:
        _MEMORY[contact].append(item)
        limit = _max_messages_per_contact()
        if len(_MEMORY[contact]) > limit:
            _MEMORY[contact] = _MEMORY[contact][-limit:]
    save_memory()
    logger.info("记忆已保存: 联系人=%s, 角色=%s, 内容=%s, 当前%d条",
                contact, role, str(content)[:30], len(_MEMORY.get(contact, [])))


def format_transcript(messages: list, is_group: bool = False) -> str:
    """把消息列表格式化为按时间顺序的对话文本（带时间戳、角色前缀）。

    这是 prompt 的唯一对话来源：调用方应先从记忆里取消息，再把结果交给这里，
    不要让 OCR 的原始窗口顺序直接进入 prompt。
    """
    parts = []
    for item in messages or []:
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        # 语音占位符和语音兜底话术不进入 AI 上下文，避免 AI 复读或拿占位符当内容
        if content.startswith("[语音") or "不方便听语音" in content:
            continue
        # 视觉模型看不清的图片/表情：保留“有一条无法识别的消息”这个事实，
        # 但不要把 [无法识别] 当成对方说的话去接。
        if content == "[无法识别]":
            content = "[对方发来一条无法识别的消息（可能是图片/表情/语音）]"
        ts = item.get("timestamp", "")
        time_tag = ""
        if ts:
            try:
                dt = datetime.fromisoformat(ts)
                time_tag = f"[{dt.year}-{dt.month:02d}-{dt.day:02d} {dt.hour:02d}:{dt.minute:02d}] "
            except (ValueError, TypeError):
                pass
        if item.get("role") == "self":
            parts.append(f"{time_tag}【我的回复】{content}")
        elif is_group:
            sender = str(item.get("sender", "")).strip()
            parts.append(f"{time_tag}{sender or '群友'}: {content}")
        else:
            parts.append(f"{time_tag}对方: {content}")
    return "\n".join(parts)


def build_context_for_reply(contact: str, max_context: int = 20, is_group: bool = False) -> str:
    """构建联系人/群聊的历史上下文，用于注入 AI 提示词。

    兼容旧接口；实际构造统一在 ai.context_builder。
    """
    from ai.context_builder import build_reply_context
    result = build_reply_context(
        contact, is_group=is_group, max_messages=max_context)
    return result["context_text"]



def get_memory_stats() -> dict:
    with _LOCK:
        total_messages = sum(len(messages) for messages in _MEMORY.values())
        contacts = [{"name": name, "count": len(messages)} for name, messages in _MEMORY.items()]
    size_mb = 0.0
    try:
        if _MEMORY_FILE.exists():
            size_mb = _MEMORY_FILE.stat().st_size / (1024 * 1024)
    except Exception:
        pass
    return {
        "total_messages": total_messages,
        "total_contacts": len(contacts),
        "storage_mb": round(size_mb, 3),
        "max_storage_gb": _MAX_STORAGE_GB,
        "contacts": contacts,
    }



def get_all_contacts() -> List[str]:
    with _LOCK:
        return list(_MEMORY.keys())




def get_contact_messages(contact: str) -> List[dict]:
    with _LOCK:
        return list(_MEMORY.get(contact, []))


def get_contact_messages_by_date(contact: str, date_str: str) -> List[dict]:
    """按日期筛选联系人消息，date_str 格式 YYYY-MM-DD"""
    with _LOCK:
        all_msgs = list(_MEMORY.get(contact, []))
    if not date_str or not date_str.startswith(date_str[:10]):
        return []
    target_date = date_str[:10]  # YYYY-MM-DD
    return [
        m for m in all_msgs
        if m.get("timestamp", "").startswith(target_date)
    ]



def delete_message(contact: str, message_index: int) -> bool:
    with _LOCK:
        if contact not in _MEMORY:
            return False
        if message_index < 0 or message_index >= len(_MEMORY[contact]):
            return False
        _MEMORY[contact].pop(message_index)
        if not _MEMORY[contact]:
            del _MEMORY[contact]
    save_memory()
    return True



def clear_contact_memory(contact: str) -> bool:
    """清空联系人的聊天记录和身份信息（包括联系号）"""
    with _LOCK:
        # 清空聊天记录
        memory_cleared = False
        if contact in _MEMORY:
            del _MEMORY[contact]
            memory_cleared = True

        # 清空身份信息
        identity_cleared = False
        if contact in _IDENTITIES:
            del _IDENTITIES[contact]
            identity_cleared = True

        # 清空联系号（独立存储）
        wxid_cleared = False
        if contact in _CONTACT_IDS:
            del _CONTACT_IDS[contact]
            wxid_cleared = True

    if memory_cleared or identity_cleared:
        save_memory()
        _save_identities()
    if wxid_cleared:
        _save_contact_ids()
    # 只要有任何数据被清除就返回 True
    return memory_cleared or identity_cleared or wxid_cleared



def clear_all_memory() -> None:
    """清空全部私聊记忆和身份信息，不影响群聊记忆"""
    with _LOCK:
        _MEMORY.clear()
        _IDENTITIES.clear()
        _CONTACT_IDS.clear()
    save_memory()
    _save_identities()
    _save_contact_ids()


def clear_all_group_memory() -> None:
    with _LOCK:
        _GROUP_MEMORY.clear()
    save_group_memory()







def export_memory() -> dict:
    with _LOCK:
        return dict(_MEMORY)


# ==================== 未回复消息检测 ====================

def get_messages_for_contact(contact: str, limit: int = 50, is_group: bool = False) -> list:
    """获取联系人的消息历史（用于二次检测）"""
    with _LOCK:
        if is_group:
            msgs = list(_GROUP_MEMORY.get(contact, []))
        else:
            msgs = list(_MEMORY.get(contact, []))
    return msgs[-limit:] if len(msgs) > limit else msgs


def _merge_key(msg: dict) -> tuple:
    """序列对齐用的消息键：只比较角色和文本，忽略时间戳/来源。"""
    return (str(msg.get("role") or "other"), str(msg.get("content") or "").strip())


def merge_ocr_messages(contact: str, ocr_messages: list, is_group: bool = False,
                       source_self: str = "manual", mark_replied: bool = False,
                       limit: int = 500) -> dict:
    """把 OCR 识别到的可见窗口合并进权威记忆。

    设计原则：
    - 记忆是权威，OCR 只负责补充“记忆里没有的新消息”；
    - 用序列对齐找出 OCR 与记忆的重叠部分，避免把同一条消息重复保存；
    - 对方消息只会在会话尾部新增；即使 OCR 把最新消息排到了窗口顶部，
      也追加到记忆尾部，而不是插到历史中间；
    - 人工发送的 self 消息（记忆里没有）按 OCR 锚点插入，保证和上下文顺序一致。

    返回:
        {"added": [...], "skipped": int, "order_conflict": bool}
    """
    empty = {"added": [], "skipped": 0, "order_conflict": False}
    if not contact or not ocr_messages:
        return empty

    # 清洗 OCR 输入，统一角色名；保留 sender 供群聊使用。
    ocr = []
    for raw in ocr_messages:
        if not isinstance(raw, dict):
            continue
        role = str(raw.get("role", "other")).strip().lower()
        if role not in ("self", "other"):
            role = "other"
        content = str(raw.get("content", "") or "").strip()
        if not content:
            continue
        item = {"role": role, "content": content}
        sender = str(raw.get("sender", "") or "").strip()
        if sender:
            item["sender"] = sender
        ocr.append(item)
    if not ocr:
        return empty

    with _LOCK:
        store = _GROUP_MEMORY if is_group else _MEMORY
        mem = store[contact]
        base = max(0, len(mem) - max(1, int(limit)))
        mem_tail = list(mem[base:])
        mem_keys = [_merge_key(m) for m in mem_tail]
        ocr_keys = [_merge_key(m) for m in ocr]

        matcher = difflib.SequenceMatcher(None, mem_keys, ocr_keys, autojunk=False)
        matched_ocr = set()
        anchor_map = {}  # OCR 下标 -> 记忆绝对下标
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "equal":
                continue
            for off in range(i2 - i1):
                j = j1 + off
                matched_ocr.add(j)
                anchor_map[j] = base + i1 + off

        # 已存在的消息：需要时补 replied 标记（必须在下标未被插入打乱前做）。
        if mark_replied:
            for j, abs_idx in anchor_map.items():
                if ocr[j]["role"] != "other":
                    continue
                if 0 <= abs_idx < len(mem) and not mem[abs_idx].get("replied"):
                    mem[abs_idx]["replied"] = True

        new_indices = [j for j in range(len(ocr)) if j not in matched_ocr]
        if not new_indices:
            if mark_replied and anchor_map:
                save_group_memory() if is_group else save_memory()
            return {"added": [], "skipped": len(ocr), "order_conflict": False}

        # OCR 把一条新的对方消息排到了匹配锚点之前 → 记录顺序冲突，供链路诊断。
        matched_after = set(anchor_map)
        order_conflict = any(
            ocr[j]["role"] == "other" and any(k > j for k in matched_after)
            for j in new_indices
        )

        now = datetime.now().isoformat(timespec="seconds")
        first_new = new_indices[0]
        anchored_self = []   # (插入位置, OCR 下标, item)
        tail_items = []      # (OCR 下标, item) —— 对方消息 / 无锚点 self，按 OCR 顺序追加到尾部
        added = []
        for j in new_indices:
            m = ocr[j]
            item = {
                "id": new_message_id(),
                "role": m["role"],
                "content": m["content"],
                "timestamp": now,
                "source": source_self if m["role"] == "self" else "other",
            }
            if m.get("sender"):
                item["sender"] = m["sender"]
            if mark_replied and m["role"] == "other":
                item["replied"] = True
            added.append(item)

            # 只有“窗口里第一条新消息”是 self 时，才按锚点插到历史中间；
            # 如果它前面已经有新的对方消息，说明它发生在这些新消息之后，
            # 应该和新消息一起按 OCR 顺序追加到尾部。
            if m["role"] == "self" and j == first_new:
                prev = max((k for k in matched_after if k < j), default=None)
                nxt = min((k for k in matched_after if k > j), default=None)
                if prev is not None:
                    anchored_self.append((anchor_map[prev] + 1, j, item))
                elif nxt is not None:
                    anchored_self.append((anchor_map[nxt], j, item))
                else:
                    tail_items.append((j, item))
            else:
                tail_items.append((j, item))

        # 先插入有锚点的人工 self 消息；同一位置按 OCR 顺序保持先后。
        grouped = defaultdict(list)
        for pos, j, item in anchored_self:
            grouped[max(base, min(pos, len(mem)))].append((j, item))
        offset = 0
        for pos in sorted(grouped):
            group = sorted(grouped[pos], key=lambda x: x[0])
            insert_at = pos + offset
            for k, (_, item) in enumerate(group):
                mem.insert(insert_at + k, item)
            offset += len(group)

        # 其余新消息按 OCR 顺序追加到尾部。
        for _, item in sorted(tail_items, key=lambda x: x[0]):
            mem.append(item)

        limit_total = _max_messages_per_contact()
        if len(mem) > limit_total:
            del mem[:len(mem) - limit_total]

    if is_group:
        save_group_memory()
    else:
        save_memory()

    logger.info(
        "OCR 合并: 联系人=%s, OCR=%d 条, 新增=%d 条, 冲突=%s",
        contact, len(ocr), len(added), order_conflict,
    )
    return {"added": added, "skipped": len(ocr) - len(added),
            "order_conflict": order_conflict}


def find_unreplied_messages(contact: str, screenshot_msgs: list, is_group: bool = False) -> list:
    """
    对比截图消息和记忆，找出未回复的消息。
    
    双重判断条件（两条都满足才视为已回复，任一不满足视为未回复）：
    1. 记忆标记：在记忆中找到同内容的已回复记录（5分钟内）
    2. 上下文判断：对方最新一条消息下方有 self 回复
    
    参数:
        contact: 联系人名称
        screenshot_msgs: 截图识别的消息列表 [{"role": "other", "content": "..."}, ...]
        is_group: 是否是群聊
    
    返回:
        未回复的消息列表
    """
    from datetime import datetime, timedelta
    
    # --- 从记忆中判断上下文：对方最新消息之后有没有 self 回复 ---
    memory_msgs = get_messages_for_contact(contact, limit=50, is_group=is_group)
    now = datetime.now()
    
    # 找记忆中最后一条 other 消息的位置，看后面有没有 self
    last_other_memory_idx = -1
    for i, mm in enumerate(memory_msgs):
        if mm.get("role") == "other":
            last_other_memory_idx = i
    has_self_after_in_memory = False
    if last_other_memory_idx >= 0:
        for mm in memory_msgs[last_other_memory_idx + 1:]:
            if mm.get("role") == "self":
                has_self_after_in_memory = True
                break
    # 记忆中对方最新消息后有 self → 已回复（上下文层面）
    context_replied = (last_other_memory_idx < 0) or has_self_after_in_memory

    unreplied = []
    for sm in screenshot_msgs:
        if sm.get("role") != "other":
            continue
        
        content = str(sm.get("content", "")).strip()
        if not content:
            continue
        
        # 在记忆中查找相同内容的已回复消息
        matched = False
        for mm in memory_msgs:
            if mm.get("role") != "other":
                continue
            if str(mm.get("content", "")).strip() != content:
                continue
            if not mm.get("replied"):
                continue
            
            # 检查时间戳
            try:
                msg_time = datetime.fromisoformat(mm["timestamp"])
                time_diff = (now - msg_time).total_seconds()
                
                # 5分钟内 = 同一条消息（已配对）
                if time_diff < 300:
                    matched = True
                    break
            except Exception:
                continue
        
        # 两条都满足才视为已回复：记忆有标记 + 上下文有回复
        is_replied = matched and context_replied
        if not is_replied:
            unreplied.append(sm)
    
    if unreplied:
        logger.info("发现 %d 条未回复消息", len(unreplied))
    
    return unreplied


def mark_message_replied(contact: str, content: str, is_group: bool = False) -> bool:
    """
    标记指定内容的最新一条消息为已回复。
    
    参数:
        contact: 联系人名称
        content: 消息内容（通过内容匹配）
        is_group: 是否是群聊
    
    返回:
        是否标记成功
    """
    if not contact or not content:
        return False
    
    content = str(content).strip()
    
    with _LOCK:
        if is_group:
            msgs = _GROUP_MEMORY.get(contact, [])
        else:
            msgs = _MEMORY.get(contact, [])
        
        # 找到内容匹配的最后一条消息（时间最新的）
        for msg in reversed(msgs):
            if msg.get("role") == "other" and str(msg.get("content", "")).strip() == content:
                msg["replied"] = True
                logger.info("标记消息为已回复: %s | %s...", contact, content[:30])
                return True
    
    logger.warning("未找到要标记的消息: %s | %s...", contact, content[:30])
    return False


def get_latest_unreplied_message(contact: str, is_group: bool = False) -> Optional[dict]:
    """
    获取最新的未回复消息（用于回复成功后标记）。
    
    参数:
        contact: 联系人名称
        is_group: 是否是群聊
    
    返回:
        最新的未回复消息（包含 timestamp），如果没有则返回 None
    """
    with _LOCK:
        if is_group:
            msgs = _GROUP_MEMORY.get(contact, [])
        else:
            msgs = _MEMORY.get(contact, [])
        
        # 从后往前找最新的未回复消息
        for msg in reversed(msgs):
            if msg.get("role") == "other" and not msg.get("replied"):
                return {"timestamp": msg.get("timestamp"), "content": msg.get("content")}
    
    return None


# ==================== 群聊记忆管理 ====================

def add_group_message(group_name: str, role: str, content: str,
                      sender: Optional[str] = None,
                      api_key: str = "", model: str = "", base_url: str = "",
                      mark_replied: bool = False,
                      dedup_limit: int = 50,
                      source: Optional[str] = None) -> None:
    """保存群聊消息到记忆，英文内容异步翻译。"""
    if not group_name or not content:
        return
    
    # 去重：只对对方消息去重，自己回复的永远保存，范围与 memory_max_context 同步
    if role != "self":
        with _LOCK:
            recent = _GROUP_MEMORY.get(group_name, [])[-dedup_limit:]
            for msg in recent:
                if msg.get("content") == str(content) and msg.get("role") == role:
                    if mark_replied and not msg.get("replied"):
                        msg["replied"] = True
                        logger.debug("更新已有群消息的 replied 标记: %s...", content[:30])
                        save_group_memory()
                    return

    item = {
        "id": new_message_id(),
        "role": role,
        "content": str(content),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "source": source or ("self" if role == "self" else "other"),
    }
    if sender:
        item["sender"] = sender
    if mark_replied:
        item["replied"] = True

    with _LOCK:
        _GROUP_MEMORY[group_name].append(item)
        limit = _max_messages_per_contact()
        if len(_GROUP_MEMORY[group_name]) > limit:
            _GROUP_MEMORY[group_name] = _GROUP_MEMORY[group_name][-limit:]
    save_group_memory()
    logger.info("群聊记忆已保存: 群=%s, 角色=%s, 内容=%s, 当前%d条",
                group_name, role, str(content)[:30], len(_GROUP_MEMORY.get(group_name, [])))

    # 如果是英文，异步翻译（与私聊逻辑一致）
    if _is_english(content) and api_key:
        def _do_translate():
            try:
                translation = _translate_to_chinese(
                    content, api_key=api_key, model=model, base_url=base_url
                )
                if translation:
                    with _LOCK:
                        msgs = _GROUP_MEMORY.get(group_name, [])
                        for msg in msgs:
                            if (msg.get("content") == str(content) and
                                msg.get("timestamp") == item["timestamp"] and
                                "translation" not in msg):
                                msg["translation"] = translation
                                break
                    save_group_memory()
                    logger.debug("群聊记忆翻译完成: %s -> %s", content[:30], translation[:30])
            except Exception as e:
                logger.debug("群聊记忆翻译异常（不影响主流程）: %s", e)
        threading.Thread(target=_do_translate, daemon=True).start()


def get_all_groups() -> List[str]:
    with _LOCK:
        return list(_GROUP_MEMORY.keys())


def get_group_messages(group_name: str) -> List[dict]:
    with _LOCK:
        return list(_GROUP_MEMORY.get(group_name, []))


def get_group_messages_by_date(group_name: str, date_str: str) -> List[dict]:
    """按日期筛选群聊消息，date_str 格式 YYYY-MM-DD"""
    with _LOCK:
        all_msgs = list(_GROUP_MEMORY.get(group_name, []))
    if not date_str:
        return []
    target_date = date_str[:10]
    return [
        m for m in all_msgs
        if m.get("timestamp", "").startswith(target_date)
    ]


def clear_group_memory(group_name: str) -> bool:
    with _LOCK:
        if group_name not in _GROUP_MEMORY:
            return False
        del _GROUP_MEMORY[group_name]
    save_group_memory()
    return True


def delete_group_message(group_name: str, message_index: int) -> bool:
    with _LOCK:
        if group_name not in _GROUP_MEMORY:
            return False
        if message_index < 0 or message_index >= len(_GROUP_MEMORY[group_name]):
            return False
        _GROUP_MEMORY[group_name].pop(message_index)
        if not _GROUP_MEMORY[group_name]:
            del _GROUP_MEMORY[group_name]
    save_group_memory()
    return True


def get_group_memory_stats() -> dict:
    with _LOCK:
        total_messages = sum(len(msgs) for msgs in _GROUP_MEMORY.values())
        groups = [{"name": name, "count": len(msgs)} for name, msgs in _GROUP_MEMORY.items()]
    size_mb = 0.0
    try:
        if _GROUP_MEMORY_FILE.exists():
            size_mb = _GROUP_MEMORY_FILE.stat().st_size / (1024 * 1024)
    except Exception:
        pass
    return {
        "total_messages": total_messages,
        "total_groups": len(groups),
        "storage_mb": round(size_mb, 3),
        "groups": groups,
    }


def export_group_memory() -> dict:
    with _LOCK:
        return dict(_GROUP_MEMORY)


# ==================== 联系人身份管理 ====================

def _load_identities() -> None:
    """从 contact_identities.json 加载身份数据"""
    global _IDENTITIES
    _ensure_data_dir()
    if not _IDENTITY_FILE.exists():
        return
    try:
        data = json.loads(_IDENTITY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _IDENTITIES = data
            logger.info("已加载联系人身份数据，数量: %d", len(_IDENTITIES))
    except Exception as exc:
        logger.warning("加载联系人身份数据失败: %s", exc)


def _save_identities() -> None:
    """保存身份数据到 JSON 文件"""
    _ensure_data_dir()
    try:
        with _LOCK:
            payload = dict(_IDENTITIES)
        tmp_file = _IDENTITY_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_IDENTITY_FILE)
    except Exception as exc:
        logger.warning("保存联系人身份数据失败: %s", exc)


def get_contact_identity(contact: str) -> Optional[dict]:
    """获取联系人身份信息，不存在返回 None。contact_id 从独立存储读取并附加。"""
    with _LOCK:
        identity = dict(_IDENTITIES.get(contact)) if contact in _IDENTITIES else None
    if identity is not None:
        wid = _CONTACT_IDS.get(contact, "")
        if wid:
            identity["contact_id"] = wid
    return identity


def get_all_identities() -> dict:
    """获取所有联系人身份。contact_id 从独立存储读取并附加。"""
    with _LOCK:
        result = {}
        for contact, identity in _IDENTITIES.items():
            entry = dict(identity)
            wid = _CONTACT_IDS.get(contact, "")
            if wid:
                entry["contact_id"] = wid
            result[contact] = entry
        return result


def save_contact_identity(contact: str, identity: dict) -> dict:
    """保存/更新联系人身份，返回保存后的数据"""
    # 只保留已知字段，丢弃多余数据（contact_id 已分离到独立存储，不在此处管理）
    allowed = {
        "remark", "relation", "personality", "habits", "occupation", "notes",
        "current_status", "purpose", "avoid_topics",
    }
    cleaned = {k: str(v).strip() for k, v in identity.items() if k in allowed and str(v).strip()}
    with _LOCK:
        if cleaned:
            _IDENTITIES[contact] = cleaned
        else:
            _IDENTITIES.pop(contact, None)
    _save_identities()
    return cleaned


def delete_contact_identity(contact: str) -> bool:
    """删除联系人身份"""
    with _LOCK:
        if contact not in _IDENTITIES:
            return False
        del _IDENTITIES[contact]
    _save_identities()
    return True


def build_identity_prompt(contact: str) -> str:
    """构建身份提示文本，用于注入 AI 提示词"""
    identity = get_contact_identity(contact)
    if not identity:
        return ""
    parts = []
    if identity.get("relation"):
        parts.append(f"关系: {identity['relation']}")
    if identity.get("remark"):
        parts.append(f"备注名: {identity['remark']}")
    if identity.get("personality"):
        parts.append(f"性格: {identity['personality']}")
    if identity.get("habits"):
        parts.append(f"习惯: {identity['habits']}")
    if identity.get("occupation"):
        parts.append(f"职业/行业: {identity['occupation']}")
    if identity.get("current_status"):
        parts.append(f"当下关系状况: {identity['current_status']}")
    if identity.get("purpose"):
        parts.append(f"主要目的: {identity['purpose']}")
    if identity.get("avoid_topics"):
        parts.append(f"忌讳回答/避免话题: {identity['avoid_topics']}")
    if identity.get("notes"):
        parts.append(f"补充说明: {identity['notes']}")
    if not parts:
        return ""
    return f"当前联系人「{contact}」的身份信息（请根据此身份调整语气和回复方式）：\n" + "\n".join(parts)


# ==================== 自我身份（主人身份）管理 ====================

def _load_self_identity() -> None:
    """从 self_identity.json 加载主人身份数据"""
    global _SELF_IDENTITY
    _ensure_data_dir()
    if not _SELF_IDENTITY_FILE.exists():
        return
    try:
        data = json.loads(_SELF_IDENTITY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _SELF_IDENTITY = data
            logger.info("已加载主人身份数据")
    except Exception as exc:
        logger.warning("加载主人身份数据失败: %s", exc)


def _save_self_identity() -> None:
    """保存主人身份数据到 JSON 文件"""
    _ensure_data_dir()
    try:
        with _LOCK:
            payload = dict(_SELF_IDENTITY)
        tmp_file = _SELF_IDENTITY_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_SELF_IDENTITY_FILE)
    except Exception as exc:
        logger.warning("保存主人身份数据失败: %s", exc)


def get_self_identity() -> dict:
    """获取主人身份信息"""
    with _LOCK:
        return dict(_SELF_IDENTITY) if _SELF_IDENTITY else {}


def save_self_identity(identity: dict) -> dict:
    """保存/更新主人身份"""
    allowed = {
        "nickname", "age", "occupation", "location", "personality",
        "speaking_style", "interests", "background", "social_style",
        "tone", "catchphrases", "values", "notes",
    }
    cleaned = {k: str(v).strip() for k, v in identity.items() if k in allowed and str(v).strip()}
    with _LOCK:
        _SELF_IDENTITY.clear()
        _SELF_IDENTITY.update(cleaned)
    _save_self_identity()
    return cleaned


def clear_self_identity() -> None:
    """清空主人身份"""
    with _LOCK:
        _SELF_IDENTITY.clear()
    _save_self_identity()


def build_self_identity_prompt() -> str:
    """构建主人身份提示文本，用于注入 AI 提示词，让 AI 以主人身份回复"""
    with _LOCK:
        identity = dict(_SELF_IDENTITY)
    if not identity:
        return ""
    parts = []
    if identity.get("nickname"):
        parts.append(f"你的名字: {identity['nickname']}")
    if identity.get("age"):
        parts.append(f"年龄: {identity['age']}")
    if identity.get("occupation"):
        parts.append(f"职业/行业: {identity['occupation']}")
    if identity.get("location"):
        parts.append(f"所在地: {identity['location']}")
    if identity.get("personality"):
        parts.append(f"性格特点: {identity['personality']}")
    if identity.get("speaking_style"):
        parts.append(f"说话风格: {identity['speaking_style']}")
    if identity.get("catchphrases"):
        parts.append(f"常用语/口癖: {identity['catchphrases']}")
    if identity.get("interests"):
        parts.append(f"兴趣爱好: {identity['interests']}")
    if identity.get("background"):
        parts.append(f"个人背景/经历: {identity['background']}")
    if identity.get("social_style"):
        parts.append(f"社交风格: {identity['social_style']}")
    if identity.get("tone"):
        parts.append(f"说话语气: {identity['tone']}")
    if identity.get("values"):
        parts.append(f"价值观/态度: {identity['values']}")
    if identity.get("notes"):
        parts.append(f"补充说明: {identity['notes']}")
    if not parts:
        return ""
    return (
        "【你是消息的主人，下面是你的身份信息。请以这个身份的口吻和风格来回复消息，"
        "模仿这个人说话的方式、语气和用词习惯】\n"
        + "\n".join(parts)
        + "\n\n【个人信息回答规则】\n"
        "1. 只有当对方主动问起时，才回答上面的年龄、所在地、职业等个人信息，不要主动报。\n"
        "2. 严格按上面记录的信息回答，不要编造没有记录的个人信息"
        "（公司名、具体地址、收入、身高、感情经历等）。\n"
        "3. 被问到没记录的信息时，自然带过或反问，不要假装知道。"
    )


def get_contact_id(contact: str) -> Optional[str]:
    """获取联系人的联系号"""
    with _LOCK:
        return _CONTACT_IDS.get(contact, "")


def get_all_contact_ids() -> dict:
    """获取所有联系人的联系号"""
    with _LOCK:
        return dict(_CONTACT_IDS)


def save_contact_id(contact: str, contact_id: str) -> None:
    """保存联系人的联系号（独立存储，不污染身份定义）"""
    contact_id = str(contact_id).strip()
    with _LOCK:
        if contact_id:
            _CONTACT_IDS[contact] = contact_id
        else:
            _CONTACT_IDS.pop(contact, None)
    _save_contact_ids()
    logger.info("联系人「%s」联系号已更新: %s", contact, contact_id)


def _load_contact_ids() -> None:
    """从 contact_ids.json 加载联系号数据"""
    global _CONTACT_IDS
    _ensure_data_dir()
    if not _CONTACT_IDS_FILE.exists():
        return
    try:
        data = json.loads(_CONTACT_IDS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _CONTACT_IDS = data
            logger.info("已加载联系号数据，数量: %d", len(_CONTACT_IDS))
    except Exception as exc:
        logger.warning("加载联系号数据失败: %s", exc)


def _save_contact_ids() -> None:
    """保存联系号数据到 JSON 文件"""
    _ensure_data_dir()
    try:
        with _LOCK:
            payload = dict(_CONTACT_IDS)
        tmp_file = _CONTACT_IDS_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_CONTACT_IDS_FILE)
    except Exception as exc:
        logger.warning("保存联系号数据失败: %s", exc)


def _migrate_contact_ids_from_identities() -> None:
    """迁移：将旧数据中 _IDENTITIES 里的 contact_id 字段迁移到独立的 _CONTACT_IDS 存储"""
    migrated = False
    with _LOCK:
        for contact, identity in list(_IDENTITIES.items()):
            wid = identity.pop("contact_id", None)
            if wid:
                _CONTACT_IDS[contact] = wid
                migrated = True
            if not identity:
                _IDENTITIES.pop(contact, None)
    if migrated:
        _save_identities()
        _save_contact_ids()
        logger.info("已迁移联系号数据到独立存储")


# ==================== 回复黑名单管理（仅支持手动添加） ====================

def _load_blacklist() -> None:
    """从 contact_blacklist.json 加载黑名单数据"""
    global _BLACKLIST
    _ensure_data_dir()
    if not _BLACKLIST_FILE.exists():
        return
    try:
        data = json.loads(_BLACKLIST_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            _BLACKLIST = list(data)
            logger.info("已加载回复黑名单，数量: %d", len(_BLACKLIST))
    except Exception as exc:
        logger.warning("加载回复黑名单失败: %s", exc)


def _save_blacklist() -> None:
    """保存黑名单数据到 JSON 文件"""
    _ensure_data_dir()
    try:
        with _LOCK:
            payload = list(_BLACKLIST)
        tmp_file = _BLACKLIST_FILE.with_suffix('.json.tmp')
        tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(_BLACKLIST_FILE)
    except Exception as exc:
        logger.warning("保存回复黑名单失败: %s", exc)


def get_blacklist() -> List[str]:
    """获取黑名单列表"""
    with _LOCK:
        return list(_BLACKLIST)


def add_to_blacklist(contact: str) -> bool:
    """手动添加联系人到黑名单（仅手动添加，不支持自动添加）"""
    if not contact or not contact.strip():
        return False
    contact = contact.strip()
    with _LOCK:
        if contact in _BLACKLIST:
            return False  # 已存在
        _BLACKLIST.append(contact)
    _save_blacklist()
    logger.info("已将「%s」加入回复黑名单", contact)
    return True


def remove_from_blacklist(contact: str) -> bool:
    """从黑名单移除联系人"""
    with _LOCK:
        if contact not in _BLACKLIST:
            return False
        _BLACKLIST.remove(contact)
    _save_blacklist()
    logger.info("已将「%s」移出回复黑名单", contact)
    return True


def should_auto_reply(contact: str) -> bool:
    """判断联系人是否应该被自动回复（不在黑名单中则返回 True）"""
    if not contact:
        return True
    with _LOCK:
        return contact.strip() not in _BLACKLIST


load_memory()
_load_identities()
_load_contact_ids()
_load_self_identity()
_load_blacklist()
_migrate_contact_ids_from_identities()


# ==================== 语言检测与翻译 ====================

def _is_english(text: str) -> bool:
    """判断文本是否主要是英文（英文字母占比远大于中文）"""
    if not text:
        return False
    chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
    english_chars = len(re.findall(r'[a-zA-Z]', text))
    # 中文字符为 0 且有英文字母 → 纯英文
    # 英文字母数 >= 中文字符数 3 倍 → 主要英文（如 "ok 收到" 不算英文，但 "I'll check it later 确认" 算）
    if chinese_chars == 0 and english_chars > 0:
        return True
    if english_chars > 0 and english_chars >= chinese_chars * 3:
        return True
    return False


def _translate_to_chinese(text: str, api_key: str, model: str = "qwen-plus",
                           base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions") -> Optional[str]:
    """调用 AI 将英文翻译为中文，失败时返回 None"""
    if not api_key or not text:
        return None
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是一个翻译助手。将用户发送的内容翻译成中文，只输出翻译结果，不要输出任何其他内容。"},
            {"role": "user", "content": text},
        ],
        "temperature": 0.3,
        "max_tokens": 500,
    }
    try:
        req = request.Request(
            base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        with request.urlopen(req, timeout=10, context=_ssl_ctx()) as resp:
            body = resp.read().decode("utf-8")
        data = json.loads(body)
        translation = data["choices"][0]["message"]["content"].strip()
        return translation if translation else None
    except Exception as e:
        logger.warning("翻译失败: %s", e)
        return None


def attach_translation_async(contact: str, item: dict, is_group: bool = False,
                             api_key: str = "", model: str = "",
                             base_url: str = "") -> None:
    """给已经写入记忆的消息补一个中文翻译（仅英文，异步、失败不影响主流程）。"""
    content = str((item or {}).get("content") or "")
    timestamp = str((item or {}).get("timestamp") or "")
    if not contact or not api_key or not content or not _is_english(content):
        return

    def _run():
        try:
            translation = _translate_to_chinese(
                content, api_key=api_key, model=model, base_url=base_url)
            if not translation:
                return
            with _LOCK:
                store = _GROUP_MEMORY if is_group else _MEMORY
                for msg in store.get(contact, []):
                    if (msg.get("content") == content
                            and msg.get("timestamp") == timestamp
                            and "translation" not in msg):
                        msg["translation"] = translation
                        break
            if is_group:
                save_group_memory()
            else:
                save_memory()
            logger.debug("记忆翻译完成: %s -> %s", content[:30], translation[:30])
        except Exception as exc:
            logger.debug("记忆翻译异常（不影响主流程）: %s", exc)

    threading.Thread(target=_run, daemon=True).start()


def add_message_with_translation(contact: str, role: str, content: str,
                                  api_key: str = "", model: str = "",
                                  base_url: str = "",
                                  sender: Optional[str] = None,
                                  mark_replied: bool = False,
                                  dedup_limit: int = 50,
                                  source: Optional[str] = None) -> None:
    """
    保存消息到记忆，如果内容是英文则异步尝试翻译并追加翻译结果。
    翻译不阻塞主流程，失败时仍保存原文。
    """
    if not contact or not content:
        return

    # 去重：只对对方消息去重，自己回复的永远保存，范围与 memory_max_context 同步
    if role != "self":
        with _LOCK:
            recent = _MEMORY.get(contact, [])[-dedup_limit:]
            for msg in recent:
                if msg.get("content") == str(content) and msg.get("role") == role:
                    if mark_replied and not msg.get("replied"):
                        msg["replied"] = True
                        logger.debug("更新已有消息的 replied 标记: %s...", content[:30])
                        save_memory()
                    return

    item = {
        "id": new_message_id(),
        "role": role,
        "content": str(content),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "source": source or ("self" if role == "self" else "other"),
    }
    if sender:
        item["sender"] = sender
    if mark_replied:
        item["replied"] = True

    with _LOCK:
        _MEMORY[contact].append(item)
        limit = _max_messages_per_contact()
        if len(_MEMORY[contact]) > limit:
            _MEMORY[contact] = _MEMORY[contact][-limit:]
    save_memory()
    logger.info("记忆已保存: 联系人=%s, 角色=%s, 内容=%s, 当前%d条",
                contact, role, str(content)[:30], len(_MEMORY.get(contact, [])))

    # 如果是英文，异步翻译
    if _is_english(content) and api_key:
        def _do_translate():
            try:
                translation = _translate_to_chinese(content, api_key=api_key, model=model, base_url=base_url)
                if translation:
                    with _LOCK:
                        msgs = _MEMORY.get(contact, [])
                        # 找到刚保存的那条消息，追加翻译
                        for msg in msgs:
                            if (msg.get("content") == str(content) and
                                msg.get("timestamp") == item["timestamp"] and
                                "translation" not in msg):
                                msg["translation"] = translation
                                break
                    save_memory()
                    logger.debug("记忆翻译完成: %s -> %s", content[:30], translation[:30])
            except Exception as e:
                logger.debug("记忆翻译异常（不影响主流程）: %s", e)
        threading.Thread(target=_do_translate, daemon=True).start()
