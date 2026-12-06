# -*- coding: utf-8 -*-
"""恋爱话术库参考模块。

按对方最新一条消息，调用「恋爱话术88」会员接口检索回复话术，作为参考片段
注入 AI 的 user message，让 AI 改写成贴合当前语境的回复。

接口协议（2026-12 实测，账号为普通会员账号）：
  POST {siteroot}/{c}/{a}  (application/x-www-form-urlencoded)
  签名：参数按 key 排序后拼接 k=encodeURI(v)，末尾接 key=签名密钥，取 MD5
  响应 data：Base64 → 与解密密钥逐字节 XOR → Base64 → JSON

设计原则：
  - 失败开放：接口异常/超时/未配置时返回空字符串，绝不阻断自动回复
  - 凭据只从本地 script_lookup.json 或环境变量读取，不写进主配置
  - 查询结果带 TTL 缓存，避免同一句话在短时间内重复调用
"""
import base64
import hashlib
import json
import logging
import os
import random
import string
import ssl
import threading
import time
import urllib.parse
import urllib.request

logger = logging.getLogger("script_lookup")

SITEROOT = "https://liaotian.hanghang.wang/api"
SIGN_KEY = "HphL4BfbCvofM3dBtABPhx2iGl1InD"
DECRYPT_KEY = "gLflnH0Bo9M9PAQWt1aG9nwOQEC3AXcp"
ACCID = "5"
PLATFORM = "windows"
CLIENT = "h5"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0 Safari/537.36"
REFERER = "https://liaotian.hanghang.wang/"

DEFAULT_MAX_RESULTS = 3
DEFAULT_TIMEOUT = 5
DEFAULT_CACHE_TTL = 300
TOKEN_TTL = 1800
MAX_CONTEXT_MESSAGES = 5

_token_lock = threading.Lock()
_session = {"token": "", "expires_at": 0.0, "userinfo": {}}

_cache_lock = threading.Lock()
_cache = {}


def _ssl_ctx():
    """与 reply_generator 保持一致：优先 certifi，缺失时退回不校验。"""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl._create_unverified_context()


def _encode_uri(value) -> str:
    """等价于 JS encodeURI。"""
    return urllib.parse.quote(str(value), safe=";,/?:@&=+$-_.!~*'()#")


def _encode_uri_component(value) -> str:
    """等价于 JS encodeURIComponent。"""
    return urllib.parse.quote(str(value), safe="-_.!~*'()")


def _is_json_container(value) -> bool:
    """等价于原前端的 isJSON：只跳过对象/数组形式的字符串值。"""
    if not isinstance(value, str):
        return False
    try:
        parsed = json.loads(value)
        return isinstance(parsed, (dict, list)) and bool(parsed)
    except Exception:
        return False


def sign_params(params: dict) -> str:
    """按原前端算法生成请求签名。"""
    data = {k: v for k, v in params.items() if k != "sign" and not _is_json_container(v)}
    parts = []
    for key in sorted(data.keys()):
        value = data[key]
        if value == "":
            continue
        text = str(value)
        if any("一" <= ch <= "龥" for ch in text):
            parts.append(f"{key}={_encode_uri_component(text)}")
        else:
            parts.append(f"{key}={_encode_uri(text)}")
    raw = "".join(parts) + "key=" + SIGN_KEY
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def decode_payload(data):
    """解密接口响应中的 data 字段。"""
    if not isinstance(data, str) or len(data) < 10:
        return data
    raw = base64.b64decode(data)
    key = DECRYPT_KEY.encode("utf-8")
    mixed = bytes(byte ^ key[i % len(key)] for i, byte in enumerate(raw))
    return json.loads(base64.b64decode(mixed).decode("utf-8"))


def _base_params() -> dict:
    return {
        "platform": PLATFORM,
        "notstr2": 0,
        "vt": int(time.time() * 1000),
        "gender": "male",
        "vn": "".join(random.choice(string.ascii_letters + string.digits) for _ in range(16)),
        "client": CLIENT,
        "ster": 1,
        "frontdomain": urllib.parse.quote(SITEROOT, safe=""),
        "accid": ACCID,
    }


def _post(component: str, action: str, params: dict, timeout: float) -> dict:
    body = _base_params()
    body.update(params)
    body["sign"] = sign_params(body)
    request = urllib.request.Request(
        f"{SITEROOT}/{component}/{action}",
        data=urllib.parse.urlencode(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
            "Referer": REFERER,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_ctx()) as response:
        return json.loads(response.read().decode("utf-8"))


def _as_int(value, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _as_float(value, default: float, low: float, high: float) -> float:
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return default


def _load_settings() -> dict:
    config = {}
    try:
        from config_manager import get_config
        config = get_config() or {}
    except Exception:
        pass

    auth = {}
    try:
        from config_manager import get_user_config_dir
        auth_path = os.path.join(str(get_user_config_dir()), "script_lookup.json")
        if os.path.exists(auth_path):
            with open(auth_path, "r", encoding="utf-8") as handle:
                auth = json.load(handle) or {}
    except Exception as exc:
        logger.debug("读取话术库凭据失败: %s", exc)

    account = os.environ.get("HUASHU_ACCOUNT") or str(auth.get("account", "")).strip()
    password = os.environ.get("HUASHU_PASSWORD") or str(auth.get("password", "")).strip()
    return {
        "enabled": bool(config.get("script_lookup_enabled", False)),
        "account": account,
        "password": password,
        "max_results": _as_int(config.get("script_lookup_max_results"), DEFAULT_MAX_RESULTS, 1, 10),
        "timeout": _as_float(config.get("script_lookup_timeout"), DEFAULT_TIMEOUT, 1.0, 15.0),
        "apply_group": bool(config.get("script_lookup_apply_group", False)),
        "cache_ttl": _as_int(config.get("script_lookup_cache_ttl"), DEFAULT_CACHE_TTL, 0, 3600),
    }


def _reset_session() -> None:
    with _token_lock:
        _session["token"] = ""
        _session["expires_at"] = 0.0
        _session["userinfo"] = {}


def _get_session(settings: dict, timeout: float):
    """返回 (token, userinfo)，token 在有效期内复用。"""
    with _token_lock:
        now = time.time()
        if _session["token"] and _session["expires_at"] > now:
            return _session["token"], _session["userinfo"]

        response = _post(
            "user", "login",
            {"account": settings["account"], "password": settings["password"]},
            timeout,
        )
        if response.get("code") != 1:
            raise RuntimeError(f"登录失败: {response.get('msg')}")
        payload = decode_payload(response.get("data", ""))
        userinfo = payload.get("userinfo", payload) if isinstance(payload, dict) else {}
        token = ""
        if isinstance(payload, dict):
            token = payload.get("token") or userinfo.get("token") or ""
        if not token:
            raise RuntimeError("登录响应缺少 token")
        _session["token"] = token
        _session["expires_at"] = now + TOKEN_TTL
        _session["userinfo"] = userinfo
        return token, userinfo


def _search_once(query: str, token: str, userinfo: dict, timeout: float) -> list:
    response = _post(
        "words", "search",
        {
            "key": query,
            "page": 1,
            "token": token,
            "gender": "male",
            "isblack": "no" if not userinfo.get("isblack") else "yes",
            "group_id": userinfo.get("group_id", 0) or 0,
            "isallopen": "no" if not userinfo.get("isallopen") else "yes",
            "isvip": "yes" if userinfo.get("vipmember") else "no",
        },
        timeout,
    )
    if response.get("code") != 1:
        raise RuntimeError(f"话术检索失败: {response.get('msg')}")
    payload = decode_payload(response.get("data", ""))
    return payload if isinstance(payload, list) else []


def _has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


def _extract_replies(items: list, max_results: int, query: str = "") -> list:
    replies = []
    seen = set()
    # 中文查询时过滤纯英文话术，避免把 "I'm fine thank you" 混进候选
    require_cjk = bool(query) and _has_cjk(query)
    for item in items:
        if not isinstance(item, dict):
            continue
        for part in item.get("content", []) or []:
            if not isinstance(part, dict):
                continue
            try:
                is_reply = int(part.get("key")) == 1
            except (TypeError, ValueError):
                continue
            if not is_reply:
                continue
            value = str(part.get("value", "")).strip()
            if not value or len(value) > 120 or value in seen:
                continue
            if require_cjk and not _has_cjk(value):
                continue
            seen.add(value)
            replies.append(value)
            if len(replies) >= max_results:
                return replies
    return replies


def lookup_reply_scripts(query: str, max_results: int = DEFAULT_MAX_RESULTS,
                         timeout: float = DEFAULT_TIMEOUT, cache_ttl: int = DEFAULT_CACHE_TTL,
                         settings: dict = None) -> list:
    """按一句话检索候选回复话术；任何异常都返回空列表。"""
    query = (query or "").strip()[:80]
    if not query:
        return []
    settings = settings or _load_settings()

    cache_key = (query, int(max_results))
    now = time.time()
    if cache_ttl > 0:
        with _cache_lock:
            hit = _cache.get(cache_key)
            if hit and hit[0] > now:
                return list(hit[1])

    try:
        token, userinfo = _get_session(settings, timeout)
        try:
            items = _search_once(query, token, userinfo, timeout)
        except RuntimeError:
            # 服务端明确拒绝（token 可能已失效）：清空后重登一次。
            # 网络超时不重试，避免拖慢自动回复。
            _reset_session()
            token, userinfo = _get_session(settings, timeout)
            items = _search_once(query, token, userinfo, timeout)
    except Exception as exc:
        logger.warning("话术库检索失败（已跳过）: %s", exc)
        return []

    replies = _extract_replies(items, max_results, query=query)
    if cache_ttl > 0 and replies:
        with _cache_lock:
            _cache[cache_key] = (now + cache_ttl, list(replies))
            if len(_cache) > 256:
                expired = [key for key, value in _cache.items() if value[0] <= now]
                for key in expired:
                    _cache.pop(key, None)
    return replies


def _is_filler(content: str) -> bool:
    """纯笑声/语气词不拿去检索话术，避免返回无关段子。"""
    return not content.strip("哈hH嘿呵嘻xX…~～!！?？.。,， 　")


def _recent_other_messages(messages) -> list:
    """取最后一段连续的对方消息（遇到自己发的消息停止），去重并保持时间正序。"""
    collected = []
    seen = set()
    for message in reversed(messages or []):
        if str(message.get("role", "")).strip() == "self":
            break
        content = str(message.get("content", "")).strip()
        if not content or content in seen:
            continue
        # 语音占位符没有语义，转写失败时不能拿 "[语音: 2s]" 去搜话术
        if content.startswith("[语音") or _is_filler(content):
            continue
        seen.add(content)
        collected.append(content[:80])
        if len(collected) >= MAX_CONTEXT_MESSAGES:
            break
    collected.reverse()
    return collected


def format_reference(query: str, replies: list) -> str:
    lines = [
        "【恋爱话术库候选回复】",
        f"对方说：{query}",
        "请从下面这些候选回复中选一条最贴合当前聊天语境的：",
    ]
    lines.extend(f"{index}. {reply}" for index, reply in enumerate(replies, 1))
    lines.append(
        "【强制要求】本轮必须从上述候选中选择一条作为回复，可结合上下文对人称、称呼和衔接"
        "做最小幅度改写；选择时要看对方这句话在当前话题里的意图，不要只按关键词硬套，"
        "从候选里选最贴合当前语境的一条。"
        "直接输出最终回复，不要输出编号、解释，也不要提到“话术库”。"
    )
    return "\n".join(lines)


def format_multi_reference(groups: list) -> str:
    """多条连续消息：按消息分组列出候选话术，要求一条回复全部覆盖。"""
    lines = [
        "【恋爱话术库候选回复】",
        "对方连续发了以下几条消息：",
    ]
    lines.extend(f"{index}. {message}" for index, (message, _) in enumerate(groups, 1))
    lines.append(
        "请先理解这几条消息的整体意思，再用一条口语化回复同时回应：能合并的合并，"
        "不要按顺序把候选句子拼在一起，也不要只答最新一条。表达上优先采用对应消息下面的候选话术："
    )
    for message, replies in groups:
        if not replies:
            continue
        lines.append(f"【对方说：{message}】")
        lines.extend(f"- {reply}" for reply in replies)
    lines.append(
        "【强制要求】最终只输出一条回复；每个问题都要回应到。对每个有候选的问题，"
        "必须从对应候选中选择一条最贴合当前话题意图的，改写后自然融进同一段回复里。"
        "直接输出最终回复，不要输出编号、解释，也不要提到“话术库”。"
    )
    return "\n".join(lines)


def build_reference_text(messages, is_group: bool = False, settings: dict = None) -> str:
    """把话术库检索结果格式化为可注入 AI 的参考片段。"""
    settings = settings or _load_settings()
    if not settings.get("enabled") or not settings.get("account") or not settings.get("password"):
        return ""
    if is_group and not settings.get("apply_group"):
        return ""
    recent = _recent_other_messages(messages)
    if not recent:
        return ""

    max_results = settings.get("max_results", DEFAULT_MAX_RESULTS)
    timeout = settings.get("timeout", DEFAULT_TIMEOUT)
    cache_ttl = settings.get("cache_ttl", DEFAULT_CACHE_TTL)

    # 单条消息：沿用原来的单选逻辑
    if len(recent) == 1:
        query = recent[0]
        if len(query) < 2:
            return ""
        replies = lookup_reply_scripts(
            query,
            max_results=max_results,
            timeout=timeout,
            cache_ttl=cache_ttl,
            settings=settings,
        )
        if not replies:
            return ""
        logger.info("话术库命中 %d 条参考话术（查询长度 %d）", len(replies), len(query))
        return format_reference(query, replies)

    # 多条连续消息：逐条检索，整体共享一个超时预算
    per_message = max(1, min(3, max_results))
    deadline = time.time() + timeout
    groups = []
    total = 0
    for message in recent:
        replies = []
        if len(message) >= 2:
            remaining = deadline - time.time()
            if remaining >= 0.5:
                replies = lookup_reply_scripts(
                    message,
                    max_results=per_message,
                    timeout=min(timeout, remaining),
                    cache_ttl=cache_ttl,
                    settings=settings,
                )
        if replies:
            total += len(replies)
        groups.append((message, replies))
    if total == 0:
        return ""
    logger.info("话术库命中 %d 条参考话术（%d 条连续消息）", total, len(recent))
    return format_multi_reference(groups)