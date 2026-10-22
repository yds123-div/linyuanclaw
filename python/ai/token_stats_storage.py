# -*- coding: utf-8 -*-
"""
Token 统计持久化存储模块
- 将 token 消耗数据保存到文件
- 支持历史记录查询
"""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

# 用户数据目录
from config_manager import get_user_data_dir

DATA_DIR = get_user_data_dir()
TOKEN_STATS_FILE = DATA_DIR / "token_stats.json"

# 确保目录存在
DATA_DIR.mkdir(parents=True, exist_ok=True)

# 内存中的当前统计数据
_current_stats = {
    "vision_total_tokens": 0,
    "vision_input_tokens": 0,
    "vision_output_tokens": 0,
    "vision_call_count": 0,
    "chat_total_tokens": 0,
    "chat_input_tokens": 0,
    "chat_output_tokens": 0,
    "chat_call_count": 0,
    "multimodal_total_tokens": 0,
    "multimodal_input_tokens": 0,
    "multimodal_output_tokens": 0,
    "multimodal_call_count": 0,
}

_lock = threading.Lock()
_dirty = False  # 脏标记：数据有变化但还没写入文件


def _load_from_file() -> dict:
    """从文件加载历史数据"""
    if not TOKEN_STATS_FILE.exists():
        return {"records": [], "current": dict(_current_stats)}
    try:
        with open(TOKEN_STATS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data
    except Exception:
        return {"records": [], "current": dict(_current_stats)}


def _save_to_file(data: dict) -> None:
    """保存数据到文件"""
    try:
        with open(TOKEN_STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_current_stats() -> dict:
    """获取当前（本次运行）的统计数据"""
    with _lock:
        return dict(_current_stats)


def add_tokens(token_type: str, input_tokens: int, output_tokens: int) -> None:
    """
    添加 token 消耗记录
    token_type: "vision"、"chat" 或 "multimodal"
    """
    global _current_stats
    
    with _lock:
        if token_type == "vision":
            _current_stats["vision_total_tokens"] += input_tokens + output_tokens
            _current_stats["vision_input_tokens"] += input_tokens
            _current_stats["vision_output_tokens"] += output_tokens
            _current_stats["vision_call_count"] += 1
        elif token_type == "chat":
            _current_stats["chat_total_tokens"] += input_tokens + output_tokens
            _current_stats["chat_input_tokens"] += input_tokens
            _current_stats["chat_output_tokens"] += output_tokens
            _current_stats["chat_call_count"] += 1
        elif token_type == "multimodal":
            _current_stats["multimodal_total_tokens"] += input_tokens + output_tokens
            _current_stats["multimodal_input_tokens"] += input_tokens
            _current_stats["multimodal_output_tokens"] += output_tokens
            _current_stats["multimodal_call_count"] += 1
        
        # 标记脏数据，延迟写入（不再每次都读写文件）
        global _dirty
        _dirty = True


def flush_stats() -> None:
    """将内存中的统计数据写入文件（有脏标记时才写）"""
    global _dirty
    with _lock:
        if not _dirty:
            return
        data = _load_from_file()
        data["current"] = dict(_current_stats)
        data["updated_at"] = datetime.now().isoformat()
        _save_to_file(data)
        _dirty = False


def _auto_flush_loop(interval: int = 30):
    """后台线程：每 interval 秒自动 flush 一次"""
    import time
    while True:
        time.sleep(interval)
        try:
            flush_stats()
        except Exception:
            pass


import threading as _threading
_flush_thread = _threading.Thread(target=_auto_flush_loop, daemon=True, name="token_stats_flush")
_flush_thread.start()


def get_all_stats() -> dict:
    """获取所有统计（包括历史记录）"""
    flush_stats()  # 查询前先确保最新数据已写入
    with _lock:
        data = _load_from_file()
        current = dict(_current_stats)
        
        # 合并历史记录中的总消耗
        total_from_records = {"total": 0, "input": 0, "output": 0, "calls": 0}
        for record in data.get("records", []):
            total_from_records["total"] += record.get("total_tokens", 0)
            total_from_records["input"] += record.get("total_input_tokens", 0)
            total_from_records["output"] += record.get("total_output_tokens", 0)
            total_from_records["calls"] += record.get("total_calls", 0)
        
        # 当前会话 + 历史记录 = 累计
        cumulative = {
            "total_tokens": current.get("vision_total_tokens", 0) + current.get("chat_total_tokens", 0) + current.get("multimodal_total_tokens", 0) + total_from_records["total"],
            "total_input_tokens": current.get("vision_input_tokens", 0) + current.get("chat_input_tokens", 0) + current.get("multimodal_input_tokens", 0) + total_from_records["input"],
            "total_output_tokens": current.get("vision_output_tokens", 0) + current.get("chat_output_tokens", 0) + current.get("multimodal_output_tokens", 0) + total_from_records["output"],
            "total_calls": current.get("vision_call_count", 0) + current.get("chat_call_count", 0) + current.get("multimodal_call_count", 0) + total_from_records["calls"],
        }
        
        return {
            "current": current,
            "cumulative": cumulative,
            "history": data.get("records", []),
            "updated_at": data.get("updated_at", ""),
        }


def reset_current() -> None:
    """重置当前统计数据，将当前数据保存为历史记录"""
    global _current_stats
    
    with _lock:
        # 读取当前数据
        current = dict(_current_stats)
        
        if current.get("vision_total_tokens", 0) > 0 or current.get("chat_total_tokens", 0) > 0 or current.get("multimodal_total_tokens", 0) > 0:
            # 保存为历史记录
            data = _load_from_file()
            
            record = {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "time": datetime.now().strftime("%H:%M:%S"),
                "total_tokens": current.get("vision_total_tokens", 0) + current.get("chat_total_tokens", 0) + current.get("multimodal_total_tokens", 0),
                "total_input_tokens": current.get("vision_input_tokens", 0) + current.get("chat_input_tokens", 0) + current.get("multimodal_input_tokens", 0),
                "total_output_tokens": current.get("vision_output_tokens", 0) + current.get("chat_output_tokens", 0) + current.get("multimodal_output_tokens", 0),
                "total_calls": current.get("vision_call_count", 0) + current.get("chat_call_count", 0) + current.get("multimodal_call_count", 0),
                "vision_total_tokens": current.get("vision_total_tokens", 0),
                "vision_input_tokens": current.get("vision_input_tokens", 0),
                "vision_output_tokens": current.get("vision_output_tokens", 0),
                "vision_call_count": current.get("vision_call_count", 0),
                "chat_total_tokens": current.get("chat_total_tokens", 0),
                "chat_input_tokens": current.get("chat_input_tokens", 0),
                "chat_output_tokens": current.get("chat_output_tokens", 0),
                "chat_call_count": current.get("chat_call_count", 0),
                "multimodal_total_tokens": current.get("multimodal_total_tokens", 0),
                "multimodal_input_tokens": current.get("multimodal_input_tokens", 0),
                "multimodal_output_tokens": current.get("multimodal_output_tokens", 0),
                "multimodal_call_count": current.get("multimodal_call_count", 0),
            }
            
            data["records"].insert(0, record)
            
            # 不限制历史记录条数，用户可自行在前端清除
            # data["records"] = data["records"][:30]
            
            data["updated_at"] = datetime.now().isoformat()
            _save_to_file(data)
        
        # 重置当前统计
        _current_stats = {
            "vision_total_tokens": 0,
            "vision_input_tokens": 0,
            "vision_output_tokens": 0,
            "vision_call_count": 0,
            "chat_total_tokens": 0,
            "chat_input_tokens": 0,
            "chat_output_tokens": 0,
            "chat_call_count": 0,
            "multimodal_total_tokens": 0,
            "multimodal_input_tokens": 0,
            "multimodal_output_tokens": 0,
            "multimodal_call_count": 0,
        }


def clear_history() -> None:
    """清除所有历史记录"""
    with _lock:
        data = {
            "records": [],
            "current": dict(_current_stats),
            "updated_at": datetime.now().isoformat(),
        }
        _save_to_file(data)


# 初始化时加载之前保存的当前数据
def _init():
    data = _load_from_file()
    if data.get("current"):
        global _current_stats
        loaded = data["current"]
        # 兼容旧数据：缺失 multimodal 字段时补 0
        for key in ("multimodal_total_tokens", "multimodal_input_tokens",
                     "multimodal_output_tokens", "multimodal_call_count"):
            loaded.setdefault(key, 0)
        _current_stats = loaded

_init()