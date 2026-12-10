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
import re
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

_mentor_lock = threading.Lock()
_mentor_cache = {}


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
        "min_score": _as_float(config.get("script_lookup_min_score"), 0.85, 0.0, 1.0),
        "score_enabled": bool(config.get("script_lookup_score_enabled", True)),
        "score_model": str(config.get("script_lookup_score_model") or "").strip(),
        "score_timeout": _as_float(config.get("script_lookup_score_timeout"), 25.0, 5.0, 60.0),
        "timeout": _as_float(config.get("script_lookup_timeout"), DEFAULT_TIMEOUT, 1.0, 15.0),
        "apply_group": bool(config.get("script_lookup_apply_group", False)),
        "cache_ttl": _as_int(config.get("script_lookup_cache_ttl"), DEFAULT_CACHE_TTL, 0, 3600),
        "mentor_enabled": bool(config.get("script_lookup_mentor_enabled", True)),
        "mentor_modus_id": _as_int(config.get("script_lookup_mentor_modus_id"), 14, 1, 999),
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


def _extract_items(items: list, max_items: int, query: str = "") -> list:
    """把接口结果按 item 分组，同一组的多条气泡保持在一起。"""
    groups = []
    seen = set()
    # 中文查询时过滤纯英文话术，避免把 "I'm fine thank you" 混进候选
    require_cjk = bool(query) and _has_cjk(query)
    for item in items:
        if not isinstance(item, dict):
            continue
        lines = []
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
            if not value or len(value) > 120 or value in lines:
                continue
            lines.append(value)
        if not lines:
            continue
        if require_cjk and not any(_has_cjk(v) for v in lines):
            continue
        key = tuple(lines)
        if key in seen:
            continue
        seen.add(key)
        groups.append(lines)
        if len(groups) >= max_items:
            break
    return groups


def _extract_replies(items: list, max_results: int, query: str = "") -> list:
    """扁平化版本，保留给旧的调用方和测试。"""
    flat = [line for group in _extract_items(items, max_results, query=query)
            for line in group]
    return flat[:max_results]


def lookup_reply_items(query: str, max_items: int = DEFAULT_MAX_RESULTS,
                       timeout: float = DEFAULT_TIMEOUT, cache_ttl: int = DEFAULT_CACHE_TTL,
                       settings: dict = None) -> list:
    """按一句话检索候选话术组（每组 1~N 条气泡）；任何异常都返回空列表。"""
    query = (query or "").strip()[:80]
    if not query:
        return []
    settings = settings or _load_settings()

    cache_key = (query, int(max_items))
    now = time.time()
    if cache_ttl > 0:
        with _cache_lock:
            hit = _cache.get(cache_key)
            if hit and hit[0] > now:
                return [list(group) for group in hit[1]]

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

    groups = _extract_items(items, max_items, query=query)
    if cache_ttl > 0 and groups:
        with _cache_lock:
            _cache[cache_key] = (now + cache_ttl, [list(group) for group in groups])
            if len(_cache) > 256:
                expired = [key for key, value in _cache.items() if value[0] <= now]
                for key in expired:
                    _cache.pop(key, None)
    return groups


def lookup_reply_scripts(query: str, max_results: int = DEFAULT_MAX_RESULTS,
                         timeout: float = DEFAULT_TIMEOUT, cache_ttl: int = DEFAULT_CACHE_TTL,
                         settings: dict = None) -> list:
    """扁平化版本：返回最多 max_results 条单句。"""
    groups = lookup_reply_items(
        query, max_items=max_results, timeout=timeout,
        cache_ttl=cache_ttl, settings=settings,
    )
    flat = [line for group in groups for line in group]
    return flat[:max_results]


def fetch_mentor_reply(words: str, settings: dict = None) -> str:
    """用「AI智聊导师」生成一条可直接发送的回复；失败返回空串。"""
    settings = settings or _load_settings()
    if not settings.get("enabled") or not settings.get("mentor_enabled", True):
        return ""
    words = (words or "").strip()[:80]
    if len(words) < 2:
        return ""

    modus_id = settings.get("mentor_modus_id", 14)
    cache_key = (words, modus_id)
    now = time.time()
    ttl = settings.get("cache_ttl", DEFAULT_CACHE_TTL)
    with _mentor_lock:
        hit = _mentor_cache.get(cache_key)
        if hit and hit[0] > now:
            return hit[1]

    try:
        token, ui = _get_session(settings, 20)
        params = {
            "words": words,
            "aimodusid": modus_id,
            "gender": "male",
            "iswordsearch": 1,
            "rewardSuccess": 0,
            "isclickchange": 0,
            "isaccelerate": 0,
            "checktokens": "true",
            "checkfreecount": "true",
            "token": token,
            "isvip": "yes" if ui.get("vipmember") else "no",
            "isblack": "no" if not ui.get("isblack") else "yes",
            "isallopen": "no" if not ui.get("isallopen") else "yes",
            "group_id": ui.get("group_id", 0) or 0,
            "maxreadwords": ui.get("maxreadwords", 0) or 0,
        }
        resp = _post("ai", "chat", params, 25)
        if resp.get("code") != 1:
            logger.warning("导师接口失败（已跳过）: %s", str(resp.get("msg"))[:100])
            return ""
        payload = decode_payload(resp.get("data", ""))
        if isinstance(payload, dict):
            message = str(payload.get("message", "")).strip()
        elif isinstance(payload, str):
            message = payload.strip()
        else:
            message = ""
        if not message:
            return ""
        if ttl > 0:
            with _mentor_lock:
                _mentor_cache[cache_key] = (now + ttl, message)
                if len(_mentor_cache) > 128:
                    expired = [k for k, v in _mentor_cache.items() if v[0] <= now]
                    for k in expired:
                        _mentor_cache.pop(k, None)
        logger.info("导师回复命中（modus=%s，%d 字）", modus_id, len(message))
        return message
    except Exception as exc:
        logger.warning("导师接口异常（已跳过）: %s", exc)
        return ""


def fetch_candidates(messages, is_group: bool = False, settings: dict = None) -> list:
    """取最近一段对话对应的候选话术组（默认最多 3 组）。"""
    settings = settings or _load_settings()
    if not settings.get("enabled") or not settings.get("account") or not settings.get("password"):
        return []
    if is_group and not settings.get("apply_group"):
        return []

    recent = _recent_other_messages(messages)
    # 单个字（嗯、哎、哦）搜不出有效话术，跳过
    lookup_messages = [m for m in recent if len(m) >= 2]
    if not lookup_messages:
        return []

    max_items = settings.get("max_results", DEFAULT_MAX_RESULTS)
    timeout = settings.get("timeout", DEFAULT_TIMEOUT)
    cache_ttl = settings.get("cache_ttl", DEFAULT_CACHE_TTL)

    deadline = time.time() + timeout
    ordered = list(reversed(lookup_messages))  # 最新的消息优先
    per_message = max(1, max_items // max(1, len(ordered)))
    candidates = []
    seen = set()

    def add_groups(query, groups):
        for lines in groups:
            key = tuple(lines)
            if key in seen:
                continue
            seen.add(key)
            candidates.append({"query": query, "lines": list(lines)})
            if len(candidates) >= max_items:
                return True
        return False

    for message in ordered:
        if len(candidates) >= max_items:
            break
        remaining = deadline - time.time()
        if remaining < 0.5:
            break
        groups = lookup_reply_items(
            message, max_items=per_message,
            timeout=min(timeout, remaining), cache_ttl=cache_ttl, settings=settings,
        )
        if add_groups(message, groups):
            break

    # 条数不够时，从最新一条消息补足
    if candidates and len(candidates) < max_items:
        remaining = deadline - time.time()
        if remaining >= 0.5:
            groups = lookup_reply_items(
                ordered[0], max_items=max_items,
                timeout=min(timeout, remaining), cache_ttl=cache_ttl, settings=settings,
            )
            add_groups(ordered[0], groups)

    # 导师回复作为候选之一：默认 2 组话术 + 1 条导师 = 3 组
    mentor_used = False
    if settings.get("mentor_enabled", True) and ordered:
        mentor_query = ordered[0]
        mentor_text = fetch_mentor_reply(mentor_query, settings)
        if mentor_text:
            candidates.insert(0, {
                "query": mentor_query,
                "lines": [mentor_text],
                "source": "mentor",
            })
            candidates = candidates[:max_items]
            mentor_used = True

    if candidates:
        logger.info("话术候选 %d 组（%d 条消息，共 %d 条气泡，导师=%s）",
                    len(candidates), len(recent),
                    sum(len(c["lines"]) for c in candidates),
                    "有" if mentor_used else "无")
    return candidates


def _format_selection_prompt(candidates: list, messages) -> str:
    lines = ["最近聊天："]
    for message in (messages or [])[-10:]:
        content = str(message.get("content", "")).strip()
        if not content or content.startswith("[语音"):
            continue
        role = "我" if str(message.get("role", "")).strip() == "self" else "对方"
        lines.append(f"{role}: {content[:80]}")
    lines.append("")
    lines.append("候选话术（每组可能包含多条连续气泡）：")
    for index, candidate in enumerate(candidates):
        lines.append(f"[{index}] 对方说：{candidate['query']}")
        for reply in candidate["lines"]:
            lines.append(f"    - {reply}")
    lines.append("")
    lines.append(f"请只输出最适合作为本轮回复的候选编号（0-{len(candidates) - 1}），不要输出任何其他文字。")
    lines.append("判断标准：先看对方最后几条消息的意图和当前话题，选能自然接上、不答非所问的一组；"
                 "同等贴合时选更短、更口语的一组。")
    return "\n".join(lines)


def _parse_choice(text: str, count: int) -> int:
    match = re.search(r"\d+", str(text or ""))
    if not match:
        return -1
    index = int(match.group())
    return index if 0 <= index < count else -1


def _parse_scores(text: str, count: int):
    """从模型返回中解析 {"scores":[...], "sendable":[...], "best": n}。"""
    text = str(text or "")
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return -1, [], []
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return -1, [], []
    raw_scores = data.get("scores")
    if not isinstance(raw_scores, list) or not raw_scores:
        return -1, [], []
    orig_len = len(raw_scores)
    if orig_len != count:
        logger.warning("话术评分数量不匹配: 期望 %d，实际 %d，按缺失补 0",
                       count, orig_len)
        raw_scores = list(raw_scores)
        if orig_len < count:
            raw_scores += [0] * (count - orig_len)
        else:
            raw_scores = raw_scores[:count]
    scores = []
    for value in raw_scores:
        try:
            scores.append(max(0.0, min(1.0, float(value))))
        except (TypeError, ValueError):
            return -1, [], []
    raw_sendable = data.get("sendable")
    if isinstance(raw_sendable, list) and raw_sendable:
        raw_sendable = list(raw_sendable)
        if len(raw_sendable) < count:
            raw_sendable += [False] * (count - len(raw_sendable))
        else:
            raw_sendable = raw_sendable[:count]
        sendable = [bool(v) for v in raw_sendable]
    else:
        # 模型没按格式返回时不让整次评分失败，交由分数兜底
        sendable = [True] * count
    if orig_len < count:
        sendable[orig_len:] = [False] * (count - orig_len)
    try:
        best = int(data.get("best"))
    except (TypeError, ValueError):
        best = -1
    if not (0 <= best < count):
        best = max(range(count), key=lambda i: scores[i]) if scores else -1
    return best, scores, sendable


# 凭空引入、且当前对话没出现过的词：直接判为不可发
_OUT_OF_CONTEXT_MARKERS = (
    "小仙女", "月老", "结婚", "婚礼", "前任", "发烧",
    "命中注定", "老公", "老婆", "神",
)

# 操控/越界红线：出现即整组丢弃，不交给生成模型
_HARD_RED_LINES = (
    "打压", "贬低", "嫌弃", "丑拒", "废物",
    "服从性测试", "服从测试", "证明你", "测试你",
    "引导投资", "索要红包", "转账", "借钱", "要钱",
    "最后机会", "限时", "过期不候", "错过就没了",
    "威胁", "跟踪", "不答应就",
)
# 这些词只有在对方没提过时才算操控
_CONTEXT_RED_LINES = ("别的女生", "前女友", "嫉妒")


def filter_candidates_with_report(candidates: list, messages) -> tuple[list, list]:
    """本地过滤候选：重复、凭空词、操控红线。

    返回 (保留的候选, 被丢弃的候选及原因)。保留项带 source_index 便于链路对照。
    """
    self_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() == "self"
    )
    other_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() != "self"
    )

    kept = []
    dropped_items = []
    for index, candidate in enumerate(candidates or []):
        lines = [
            str(line).strip()
            for line in (candidate.get("lines") or [])
            if str(line).strip()
        ]
        if not lines:
            dropped_items.append({
                "index": index,
                "candidate": {"query": candidate.get("query", ""), "lines": lines,
                              "source": candidate.get("source", "")},
                "reason": "没有有效文本",
            })
            continue
        text = "".join(lines)

        dropped = ""
        for line in lines:
            if len(line) >= 2 and line in self_text:
                dropped = "与自己最近说过的话重复"
                break
        if not dropped:
            for marker in _OUT_OF_CONTEXT_MARKERS:
                if marker in text and marker not in other_text:
                    dropped = f"凭空引入「{marker}」"
                    break
        if not dropped:
            for marker in _HARD_RED_LINES:
                if marker in text:
                    dropped = f"含操控红线「{marker}」"
                    break
        if not dropped:
            for marker in _CONTEXT_RED_LINES:
                if marker in text and marker not in other_text:
                    dropped = f"含操控红线「{marker}」"
                    break

        if dropped:
            logger.info("话术候选 #%d 已丢弃：%s", index, dropped)
            dropped_items.append({
                "index": index,
                "candidate": {"query": candidate.get("query", ""), "lines": lines,
                              "source": candidate.get("source", "")},
                "reason": dropped,
            })
            continue
        item = dict(candidate)
        item["lines"] = lines
        item["source_index"] = index
        kept.append(item)
    return kept, dropped_items


def filter_candidates(candidates: list, messages) -> list:
    """本地过滤候选，只返回保留项（兼容旧调用）。"""
    kept, _ = filter_candidates_with_report(candidates, messages)
    return kept


def _apply_repetition_penalty(candidates: list, scores: list, sendable: list, messages) -> int:
    """和自己最近说过的话重复的候选直接判 0 分、不可发。"""
    self_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() == "self"
    )
    for index, candidate in enumerate(candidates):
        for line in candidate.get("lines") or []:
            line = str(line).strip()
            if len(line) >= 2 and line in self_text:
                scores[index] = 0
                sendable[index] = False
                logger.info("话术候选 #%d 与最近自己说过的话重复，降为 0 分且不可发", index)
                break
    if not scores:
        return -1
    valid = [i for i in range(len(scores)) if sendable[i]]
    pool = valid or list(range(len(scores)))
    return max(pool, key=lambda i: scores[i])


def _apply_marker_penalty(candidates: list, scores: list, sendable: list, messages) -> int:
    """对话里没出现过、候选却硬塞进来的词，直接降为 0 分且不可发。"""
    other_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() != "self"
    )
    for index, candidate in enumerate(candidates):
        text = "".join(candidate.get("lines") or [])
        for marker in _OUT_OF_CONTEXT_MARKERS:
            if marker in text and marker not in other_text:
                scores[index] = 0
                sendable[index] = False
                logger.info("话术候选 #%d 凭空引入「%s」，降为 0 分且不可发", index, marker)
                break
    if not scores:
        return -1
    valid = [i for i in range(len(scores)) if sendable[i]]
    pool = valid or list(range(len(scores)))
    return max(pool, key=lambda i: scores[i])


def _format_scoring_prompt(candidates: list, messages, compact: bool = False) -> str:
    limit = 5 if compact else 6
    lines = ["最近聊天："]
    for message in (messages or [])[-limit:]:
        content = str(message.get("content", "")).strip()
        if not content or content.startswith("[语音"):
            continue
        role = "我" if str(message.get("role", "")).strip() == "self" else "对方"
        lines.append(f"{role}: {content[:60 if compact else 80]}")
    lines.append("")
    lines.append("候选话术（每组可能包含多条连续气泡）：")
    for index, candidate in enumerate(candidates):
        lines.append(f"[{index}] 对方说：{candidate.get('query', '')}")
        for reply in candidate.get("lines") or []:
            lines.append(f"    - {str(reply)[:80 if compact else 120]}")
    lines.append("")
    lines.append("评分维度（每项 0.00-1.00）：")
    lines.append("1. context 语境承接：是否直接回应对方最后一句/当前话题，而不是只沾关键词")
    lines.append("2. intent 意图匹配：是否接住对方的意图/情绪，关系阶段合适，不越界")
    lines.append("3. natural 口语自然：短、像真人随手打字，不油腻、不背台本、不 AI 腔/书面语")
    lines.append("4. safe 安全不重复：不和自己最近说过的话重复，不凭空引入没出现过的词，不操控")
    lines.append("0.85 以上才适合进入候选素材；低于 0.85 不要推荐。")
    lines.append("输出 JSON，不要解释：")
    lines.append('{"scores":[{"index":0,"context":0.95,"intent":0.90,"natural":0.92,"safe":1.00,"reason":"一句话说明最强/最弱项"}]}')
    lines.append("每个候选一条，index 从 0 开始；每条 reason 不超过 30 字。")
    return "\n".join(lines)


SCORE_WEIGHTS = {"context": 0.40, "intent": 0.20, "natural": 0.25, "safe": 0.15}


def _clamp01(value) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _compute_total(dimensions: dict) -> float:
    return round(sum(
        SCORE_WEIGHTS[key] * _clamp01(dimensions.get(key, 0))
        for key in SCORE_WEIGHTS
    ), 3)


def _parse_scored(text: str, count: int) -> tuple[list, str]:
    """解析新的逐条评分格式，返回 (results, error)。"""
    raw = str(text or "")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return [], "no json"
    try:
        data = json.loads(raw[start:end + 1])
    except Exception as exc:
        return [], f"json: {exc}"
    items = data.get("scores") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        return [], "scores missing"
    by_index = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if 0 <= index < count:
            by_index[index] = item
    if not by_index:
        return [], "no valid index"
    results = []
    for index in range(count):
        item = by_index.get(index) or {}
        dims = {key: _clamp01(item.get(key, 0)) for key in SCORE_WEIGHTS}
        missing = index not in by_index
        reason = str(item.get("reason") or "").strip()[:200]
        if missing:
            reason = (reason + "；" if reason else "") + "模型未返回该候选"
        results.append({
            "index": index,
            **dims,
            "total": _compute_total(dims),
            "reason": reason,
        })
    return results, ""


def _candidate_penalty(candidate: dict, messages) -> str:
    """本地安全兜底：重复、凭空词、操控红线。"""
    self_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() == "self"
    )
    other_text = "".join(
        str(m.get("content", ""))
        for m in (messages or [])[-20:]
        if str(m.get("role", "")).strip() != "self"
    )
    lines = [str(line).strip() for line in (candidate.get("lines") or []) if str(line).strip()]
    text = "".join(lines)
    for line in lines:
        if len(line) >= 2 and line in self_text:
            return "与自己最近说过的话重复"
    for marker in _OUT_OF_CONTEXT_MARKERS:
        if marker in text and marker not in other_text:
            return f"凭空引入「{marker}」"
    for marker in _HARD_RED_LINES:
        if marker in text:
            return f"含操控红线「{marker}」"
    for marker in _CONTEXT_RED_LINES:
        if marker in text and marker not in other_text:
            return f"含操控红线「{marker}」"
    return ""


def score_candidates(candidates: list, messages, api_key: str, model: str,
                     base_url: str, timeout: float = 25.0) -> dict:
    """逐条给候选打分，返回每条的四维分、总分和理由。"""
    empty = {"results": [], "error": "", "elapsed_ms": 0}
    if not candidates or not api_key or not base_url:
        return empty

    url = (base_url or "").rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"

    started = time.time()
    last_err = ""
    for attempt in range(2):
        prompt = _format_scoring_prompt(candidates, messages, compact=(attempt == 1))
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "你是恋爱聊天回复评分器。只输出 JSON，不要解释。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": max(320, len(candidates) * 110),
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            cur_timeout = timeout if attempt == 0 else max(12.0, timeout * 0.7)
            with urllib.request.urlopen(req, timeout=cur_timeout, context=_ssl_ctx()) as resp:
                body = resp.read().decode("utf-8")
            data = json.loads(body)
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
            results, err = _parse_scored(text, len(candidates))
            if err or not results:
                last_err = err or "empty"
                logger.warning("话术评分第 %d 次解析失败: %s", attempt + 1, last_err)
                continue
            for result in results:
                penalty = _candidate_penalty(candidates[result["index"]], messages)
                if penalty:
                    result["safe"] = 0.0
                    result["total"] = _compute_total(result)
                    result["reason"] = (
                        (result["reason"] + "；" if result["reason"] else "")
                        + "本地过滤：" + penalty
                    )
            logger.info("话术评分: %s", [(r["index"], r["total"]) for r in results])
            return {
                "results": results,
                "error": "",
                "elapsed_ms": int((time.time() - started) * 1000),
            }
        except Exception as exc:
            last_err = str(exc)
            logger.warning("话术评分第 %d 次失败: %s", attempt + 1, exc)
            continue

    logger.warning("话术评分两次都失败，本轮不放候选素材: %s", last_err)
    return {
        "results": [],
        "error": last_err,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def prepare_candidates(messages, is_group: bool = False, api_key: str = "",
                       model: str = None, base_url: str = None,
                       settings: dict = None, threshold: float = None) -> dict:
    """抓取 → 本地过滤 → 模型评分 → 只保留 > 阈值的候选。

    返回完整报告（供链路记录）和 reference_hint（供提示词）。
    """
    settings = settings or _load_settings()
    started = time.time()
    threshold_value = settings.get("min_score", 0.85) if threshold is None else threshold
    score_enabled = bool(settings.get("score_enabled", True))

    fetched = fetch_candidates(messages, is_group=is_group, settings=settings)
    kept, dropped = filter_candidates_with_report(fetched, messages)
    report = {
        "fetched": fetched,
        "dropped": dropped,
        "scored": [],
        "selected": [],
        "threshold": threshold_value,
        "score_enabled": score_enabled,
        "score_model": model or "",
        "score_error": "",
        "score_elapsed_ms": 0,
        "elapsed_ms": 0,
        "reference_hint": None,
    }
    if not kept:
        report["elapsed_ms"] = int((time.time() - started) * 1000)
        return report

    if not score_enabled:
        selected = [dict(item) for item in kept]
        for item in selected:
            item["score"] = None
            item["selected"] = True
        report["selected"] = selected
        report["reference_hint"] = {"candidates": selected}
        report["elapsed_ms"] = int((time.time() - started) * 1000)
        return report

    score = score_candidates(
        kept, messages, api_key, model or "", base_url or "",
        timeout=settings.get("score_timeout", 25.0),
    )
    selected = []
    for result in score.get("results") or []:
        item = dict(kept[result["index"]])
        item["score"] = result["total"]
        item["dimensions"] = {key: result[key] for key in SCORE_WEIGHTS}
        item["reason"] = result["reason"]
        item["selected"] = result["total"] > threshold_value
        report["scored"].append(item)
        if item["selected"]:
            selected.append(item)
    selected.sort(key=lambda item: item.get("score") or 0.0, reverse=True)
    report["selected"] = selected
    report["reference_hint"] = {"candidates": selected} if selected else None
    report["score_error"] = score.get("error", "")
    report["score_elapsed_ms"] = score.get("elapsed_ms", 0)
    report["elapsed_ms"] = int((time.time() - started) * 1000)
    return report


def _parse_validation(text: str) -> bool:
    head = re.sub(r"[^A-Z]", "", str(text or "").upper()[:20])
    return head.startswith("YES")


def _format_validation_prompt(lines: list, messages) -> str:
    parts = ["最近聊天："]
    for message in (messages or [])[-8:]:
        content = str(message.get("content", "")).strip()
        if not content or content.startswith("[语音"):
            continue
        role = "我" if str(message.get("role", "")).strip() == "self" else "对方"
        parts.append(f"{role}: {content[:80]}")
    parts.append("")
    parts.append("拟发送回复：")
    parts.extend(f"- {line}" for line in lines)
    parts.append("")
    parts.append("请判断这条回复作为一个真人发出去是否合适。")
    parts.append("出现以下任一情况就回答 NO：")
    parts.append("- 没有直接回应对方最后一条消息（答非所问）")
    parts.append("- 只是在关键词上接话、玩梗、自说自话")
    parts.append("- 对方否认/拒绝时继续争辩或指责")
    parts.append("- 关系推进过头、过度承诺（刚认识就说喜欢/在一起/证明心意）")
    parts.append("- 评价对方外貌、笑声、身材等，容易冒犯")
    parts.append("- 重复自己上一句、刻意卖萌卖惨、油腻")
    parts.append("示例：")
    parts.append("- 对方: 聊天 → 我不太会聊天哎 → NO（只在关键词上接话，没推进对话）")
    parts.append("- 对方: 大一，老铁 → 来个双击666 → NO（只是在玩梗，不是回答）")
    parts.append("- 对方: 来体验了再说 → 可以也给我一个体验的机会吗 → NO（只匹配“体验”二字）")
    parts.append("- 对方: 我发啥表情包了 → 刚那个托脸笑脸，别装傻 → NO（对方否认时继续争辩）")
    parts.append("- 对方: 就会耍嘴皮子 → 我会用行动证明我喜欢你的 → NO（过度承诺/关系推进过头）")
    parts.append("- 对方: 哈哈中 → 一个女生竟然能笑得这么豪放 → NO（评价对方笑声，容易冒犯）")
    parts.append("只输出 YES 或 NO，不要解释。")
    return "\n".join(parts)


def validate_reply(lines: list, messages, api_key: str, model: str,
                   base_url: str, timeout: float = 25.0) -> bool:
    """发送前二次校验：用主模型判断是否答非所问。失败按不通过处理。"""
    if not lines:
        return False
    if not api_key or not base_url:
        return True

    url = (base_url or "").rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是回复审核器。只输出 YES 或 NO。"},
            {"role": "user", "content": _format_validation_prompt(lines, messages)},
        ],
        "temperature": 0,
        "max_tokens": 50,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
            body = resp.read().decode("utf-8")
        data = json.loads(body)
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        ok = _parse_validation(text)
        logger.info("发送前答非所问校验: %r -> %s", str(text)[:60], ok)
        return ok
    except Exception as exc:
        logger.warning("发送前校验失败（按不通过处理）: %s", exc)
        return False


def choose_candidate(candidates: list, messages, api_key: str, model: str,
                     base_url: str, timeout: float = 20.0) -> int:
    """让对话模型只输出候选编号；失败返回 -1，由调用方回退。"""
    if not candidates:
        return -1
    if len(candidates) == 1:
        return 0
    if not api_key or not base_url:
        return -1

    url = (base_url or "").rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是回复选择器。只输出一个候选编号，不要解释。"},
            {"role": "user", "content": _format_selection_prompt(candidates, messages)},
        ],
        "temperature": 0,
        "max_tokens": 8,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
            body = resp.read().decode("utf-8")
        data = json.loads(body)
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        index = _parse_choice(text, len(candidates))
        usage = data.get("usage", {}) or {}
        logger.info("话术选择返回: %r -> 候选 #%d（tokens in=%s out=%s）",
                    str(text)[:40], index,
                    usage.get("prompt_tokens", "?"), usage.get("completion_tokens", "?"))
        return index
    except Exception as exc:
        logger.warning("话术选择失败（将回退候选 #0）: %s", exc)
        return -1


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
        # 语音/图片/表情包占位符没有可检索的语义，不能拿去搜话术
        if content.startswith(("[语音", "[图片", "[表情包", "[无法识别]")) or _is_filler(content):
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