# -*- coding: utf-8 -*-
"""全局配置管理"""
import json
import os
import sys
from pathlib import Path

_config = {}
_config_path = ""
_config_readonly_path = ""  # 打包后只读的原始配置路径

# 用户数据根目录（所有模块统一使用）
_user_data_dir = None

# 当前活跃用户（由 main.py 在登录/退出时设置，save_config 用此同步用户配置）
_current_active_user = ""


def set_active_user(user_id: str):
    """设置当前活跃用户（登录时调用）"""
    global _current_active_user
    _current_active_user = user_id


def get_active_user() -> str:
    """获取当前活跃用户"""
    return _current_active_user


def get_app_data_root():
    """获取应用数据根目录 %APPDATA%/LinYuanClaw/（打包后）或项目根目录（开发时）"""
    global _user_data_dir
    if _user_data_dir is not None:
        return _user_data_dir
    if getattr(sys, 'frozen', False):
        app_data = os.environ.get('APPDATA', os.path.expanduser('~'))
        _user_data_dir = Path(app_data) / 'LinYuanClaw'
    else:
        _user_data_dir = Path(__file__).resolve().parent.parent  # 项目根目录
    return _user_data_dir


def get_user_data_dir():
    """获取用户数据子目录（聊天记忆、token统计等）"""
    d = get_app_data_root() / 'data'
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_user_config_dir():
    """获取用户配置目录"""
    d = get_app_data_root() / 'config'
    d.mkdir(parents=True, exist_ok=True)
    return d

def load_config(path):
    """加载配置文件"""
    global _config, _config_path, _config_readonly_path
    _config_readonly_path = path

    # 打包后：将配置复制到用户数据目录（Program Files 不可写）
    if getattr(sys, 'frozen', False):
        app_data = os.environ.get('APPDATA', os.path.expanduser('~'))
        user_dir = os.path.join(app_data, 'LinYuanClaw', 'config')
        os.makedirs(user_dir, exist_ok=True)
        _config_path = os.path.join(user_dir, 'config.json')
        # 首次运行：从只读目录复制默认配置
        if not os.path.exists(_config_path) and os.path.exists(path):
            import shutil
            shutil.copy2(path, _config_path)
    else:
        _config_path = path

    if os.path.exists(_config_path):
        with open(_config_path, "r", encoding="utf-8") as f:
            _config = json.load(f)
    else:
        _config = {}

def get_config():
    return _config

def save_config():
    if _config_path:
        with open(_config_path, "w", encoding="utf-8") as f:
            json.dump(_config, f, ensure_ascii=False, indent=2)
        # 如果有活跃用户，同步保存到用户配置文件（防止重启后丢失）
        try:
            if _current_active_user and _config_path:
                import shutil
                cfg_dir = get_user_config_dir()
                safe_name = _current_active_user.replace("+", "_").replace("/", "_")
                user_file = os.path.join(cfg_dir, f"config_user_{safe_name}.json")
                shutil.copy2(_config_path, user_file)
        except Exception:
            pass
