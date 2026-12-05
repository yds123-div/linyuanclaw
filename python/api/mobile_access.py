# -*- coding: utf-8 -*-
"""手机遥控访问控制

职责：
  1. 管理一次性配对码（桌面端展示，手机输入）
  2. 管理移动设备长期令牌（持久化到用户数据目录，仅保存哈希）
  3. 判断请求是否来自本机回环地址
  4. 给出局域网可访问地址和端口

安全约定：
  - 非回环请求必须携带已配对的移动令牌
  - 令牌只在配对成功时返回一次，服务端只保存 SHA-256 哈希
  - 配对码 10 分钟过期、一次有效；连续失败会锁定并自动换码
"""
import hashlib
import hmac
import json
import secrets
import socket
import threading
import time
from datetime import datetime

from config_manager import get_user_data_dir

_LOCK = threading.RLock()
_STATE_FILE = get_user_data_dir() / "mobile_devices.json"
_STATE = {"devices": []}

_PAIRING_CODE = None
_PAIRING_EXPIRES = 0.0
_PAIRING_FAILS = 0
_PAIRING_LOCKED_UNTIL = 0.0

PAIRING_TTL_SECONDS = 600
_PAIRING_MAX_FAILS = 10
_PAIRING_LOCK_SECONDS = 60
_MAX_DEVICES = 8
_PERSIST_INTERVAL_SECONDS = 60
_last_persist = 0.0
_runtime_port = 9527
_boot_lan_enabled = False

# 非回环请求允许访问的接口白名单（其余 /api 一律拒绝）
_MOBILE_ALLOWED = {
    ("POST", "/api/mobile/pair"),
    ("GET", "/api/mobile/ping"),
    ("GET", "/api/mobile/state"),
    ("GET", "/api/mobile/session"),
    ("GET", "/api/mobile/screenshot"),
    ("GET", "/api/mobile/config"),
    ("PUT", "/api/mobile/config"),
    ("POST", "/api/mobile/control"),
    ("POST", "/api/mobile/window"),
    ("POST", "/api/mobile/send"),
    ("POST", "/api/mobile/check"),
}

# 非回环请求中不需要令牌的接口（仅配对本身）
_MOBILE_PUBLIC = {
    ("POST", "/api/mobile/pair"),
}


def set_port(port):
    global _runtime_port
    try:
        _runtime_port = int(port)
    except (TypeError, ValueError):
        pass


def get_port():
    return _runtime_port


def set_boot_enabled(enabled):
    """记录本次启动时局域网访问是否开启，用于提示“需重启生效”。"""
    global _boot_lan_enabled
    _boot_lan_enabled = bool(enabled)


def boot_enabled():
    return _boot_lan_enabled


def init():
    """启动时加载已配对设备。"""
    _load()


def _load():
    global _STATE
    try:
        if _STATE_FILE.exists():
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("devices"), list):
                _STATE = {"devices": [d for d in data["devices"] if isinstance(d, dict)]}
    except Exception:
        _STATE = {"devices": []}


def _save():
    global _last_persist
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(
            json.dumps(_STATE, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _last_persist = time.time()
    except Exception:
        pass


def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _ensure_code_locked():
    global _PAIRING_CODE, _PAIRING_EXPIRES
    now = time.time()
    if _PAIRING_CODE is None or now >= _PAIRING_EXPIRES:
        _rotate_locked()
    return _PAIRING_CODE, _PAIRING_EXPIRES


def _rotate_locked():
    global _PAIRING_CODE, _PAIRING_EXPIRES, _PAIRING_FAILS, _PAIRING_LOCKED_UNTIL
    _PAIRING_CODE = f"{secrets.randbelow(1000000):06d}"
    _PAIRING_EXPIRES = time.time() + PAIRING_TTL_SECONDS
    _PAIRING_FAILS = 0
    _PAIRING_LOCKED_UNTIL = 0.0


def rotate_pairing_code():
    """桌面端手动重新生成配对码。"""
    with _LOCK:
        _rotate_locked()
        return {
            "code": _PAIRING_CODE,
            "expires_in": max(0, int(_PAIRING_EXPIRES - time.time())),
        }


def is_loopback(host):
    if not host:
        return False
    h = str(host).strip().lower()
    if h.startswith("::ffff:"):
        h = h[7:]
    if h in ("::1", "0:0:0:0:0:0:0:1", "localhost", "127.0.0.1"):
        return True
    return h.startswith("127.")


def _normalize(method, path):
    method = (method or "").upper()
    path = path or ""
    if path != "/":
        path = path.rstrip("/")
    return method, path


def is_mobile_allowed(method, path):
    return _normalize(method, path) in _MOBILE_ALLOWED


def is_mobile_public(method, path):
    return _normalize(method, path) in _MOBILE_PUBLIC


def get_lan_addresses():
    """返回本机局域网 IPv4 地址，最常见的地址排在前面。"""
    addresses = []

    def _add(ip):
        if not ip:
            return
        ip = str(ip).strip()
        if not ip or ip.startswith("127.") or ip.startswith("169.254.") or ip in addresses:
            return
        addresses.append(ip)

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            _add(sock.getsockname()[0])
        finally:
            sock.close()
    except Exception:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(info[4][0])
    except Exception:
        pass

    return addresses


def pairing_info(enabled):
    """给桌面端展示的配对信息。"""
    with _LOCK:
        code, expires = _ensure_code_locked()
        port = _runtime_port
        return {
            "enabled": bool(enabled),
            "code": code,
            "expires_in": max(0, int(expires - time.time())),
            "expires_at": datetime.fromtimestamp(expires).isoformat(timespec="seconds"),
            "port": port,
            "urls": [f"http://{ip}:{port}/mobile.html" for ip in get_lan_addresses()],
            "device_count": len(_STATE.get("devices", [])),
        }


def _clean_name(name):
    name = (name or "").strip()
    name = "".join(ch for ch in name if ch.isprintable())
    return (name or "手机")[:40]


def pair(code, device_name, client_ip=""):
    """用配对码换取长期令牌。"""
    global _PAIRING_FAILS, _PAIRING_LOCKED_UNTIL
    code = str(code or "").strip()
    now = time.time()

    with _LOCK:
        if _PAIRING_LOCKED_UNTIL > now:
            return {
                "ok": False,
                "error": f"尝试次数过多，请等待 {int(_PAIRING_LOCKED_UNTIL - now) + 1} 秒",
            }
        if not code:
            return {"ok": False, "error": "请输入配对码"}
        if _PAIRING_CODE is None or now >= _PAIRING_EXPIRES:
            return {"ok": False, "error": "配对码已过期，请在电脑端重新生成"}
        if not hmac.compare_digest(code, _PAIRING_CODE):
            _PAIRING_FAILS += 1
            if _PAIRING_FAILS >= _PAIRING_MAX_FAILS:
                _rotate_locked()
                _PAIRING_LOCKED_UNTIL = now + _PAIRING_LOCK_SECONDS
                return {"ok": False, "error": "尝试次数过多，配对码已更换，请在电脑端查看新码"}
            return {"ok": False, "error": "配对码不正确"}

        devices = _STATE.setdefault("devices", [])
        if len(devices) >= _MAX_DEVICES:
            return {"ok": False, "error": "已配对的设备过多，请先在电脑端撤销旧设备"}

        token = "lym_" + secrets.token_hex(32)
        device = {
            "id": secrets.token_hex(4),
            "name": _clean_name(device_name),
            "hash": _hash_token(token),
            "created": datetime.now().isoformat(timespec="seconds"),
            "last_seen": datetime.now().isoformat(timespec="seconds"),
            "last_ip": str(client_ip or ""),
        }
        devices.append(device)
        _save()
        _rotate_locked()  # 配对码一次有效
        return {"ok": True, "token": token, "device_id": device["id"], "name": device["name"]}


def verify_token(token):
    """校验移动令牌，成功返回设备信息，失败返回 None。"""
    global _last_persist
    token = str(token or "").strip()
    if len(token) < 20:
        return None
    digest = _hash_token(token)
    now = time.time()
    with _LOCK:
        for device in _STATE.get("devices", []):
            stored = device.get("hash", "")
            if stored and hmac.compare_digest(digest, stored):
                device["last_seen"] = datetime.now().isoformat(timespec="seconds")
                if now - _last_persist >= _PERSIST_INTERVAL_SECONDS:
                    _save()
                return {
                    "id": device.get("id", ""),
                    "name": device.get("name", ""),
                }
    return None


def list_devices():
    with _LOCK:
        return [
            {
                "id": d.get("id", ""),
                "name": d.get("name", ""),
                "created": d.get("created", ""),
                "last_seen": d.get("last_seen", ""),
                "last_ip": d.get("last_ip", ""),
            }
            for d in _STATE.get("devices", [])
        ]


def revoke_device(device_id):
    with _LOCK:
        devices = _STATE.get("devices", [])
        kept = [d for d in devices if d.get("id") != device_id]
        if len(kept) == len(devices):
            return False
        _STATE["devices"] = kept
        _save()
        return True