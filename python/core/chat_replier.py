# -*- coding: utf-8 -*-
"""
Lin渊Claw - 回复引擎 + 核心处理流程
包含：生成回复、发送回复、主处理循环 process_message、消息回调 on_message_detected
"""
import random
import threading
import time
import numpy as np
from datetime import datetime

from ai.reply_generator import generate_reply, generate_unified_reply
from ai.chat_memory import (
    add_message, add_group_message, add_message_with_translation,
    find_unreplied_messages, get_contact_id, get_messages_for_contact,
    save_contact_id as _save_contact_id,
    should_auto_reply, mark_message_replied,
)
from ai.human_transfer import check_need_transfer

import core.globals as G
from core import tracing as _tracing
# 使用 G.xxx 而非 from import，避免值拷贝导致启动时注入的实例为 None
from core.chat_recognizer import (
    _recognize_current_chat, _should_reply, _is_directed_at_me,
    _save_messages, _open_first_unread_chat, _try_fetch_contact_id,
)
from core.app_helpers import _validate_ai_config, get_active_model_config

# 网页平台：每个联系人上次已回复的“对方消息序列”签名
_WEB_LAST_OTHER_SIG = {}

# 已转人工的联系人（本次进程内生效，重启后清空）。
_AI_HANDOFF_CONTACTS = set()


def _run_state_update(contact_name: str, api_key: str, model: str,
                      base_url: str, is_group: bool):
    try:
        from ai.contact_state import maybe_update_state
        maybe_update_state(
            contact_name,
            api_key=api_key,
            model=model,
            base_url=base_url,
            is_group=is_group,
        )
    except Exception as exc:
        G.logger.warning("更新联系人状态失败（不影响主流程）: %s", exc)


def _schedule_state_update(contact_name: str, c: dict, is_group: bool = False):
    """发送成功后后台更新结构化记忆，不阻塞回复链路。"""
    if not contact_name or not c.get("context_state_enabled", True):
        return
    try:
        key, model, url = get_active_model_config(c, "chat")
        if not key:
            return
        threading.Thread(
            target=_run_state_update,
            args=(contact_name, key, model, url, is_group),
            daemon=True,
        ).start()
    except Exception as exc:
        G.logger.debug("调度联系人状态更新失败: %s", exc)


def _latest_other_from_memory(contact_name: str, is_group: bool = False) -> str:
    """从权威记忆里取最后一条对方消息（不用 OCR 的窗口顺序）。"""
    try:
        msgs = get_messages_for_contact(contact_name, limit=20, is_group=is_group)
    except Exception:
        return ""
    for msg in reversed(msgs):
        if str(msg.get("role") or "") != "other":
            continue
        content = str(msg.get("content") or "").strip()
        if content:
            return content
    return ""


def _recent_self_messages(contact_name: str, limit: int = 5,
                          is_group: bool = False) -> list:
    """最近几条机器人自己发出的消息，用于复读检查。"""
    try:
        msgs = get_messages_for_contact(contact_name, limit=30, is_group=is_group)
    except Exception:
        return []
    out = []
    for msg in reversed(msgs):
        if str(msg.get("role") or "") != "self":
            continue
        content = str(msg.get("content") or "").strip()
        if content:
            out.append(content)
        if len(out) >= limit:
            break
    return out


def _is_web_config(c: dict) -> bool:
    pc = (c.get("platforms", {}) or {}).get(
        c.get("active_platform", ""), {}) or {}
    return (
        (pc.get("message_recognition", {}) or {}).get("method") == "raw_vision"
        or (pc.get("message_detection", {}) or {}).get("method") == "unread_poll"
    )


def _send_fixed_reply(c: dict, contact_name: str, text: str, is_group: bool = False,
                      save_memory: bool = True):
    """发送一条固定兜底回复（不走 AI 生成）。"""
    _vk, _vm, _vu = get_active_model_config(c, "vision")
    ok = G.rpa_executor.send_message(
        text,
        speed_min=c.get("typing_speed_min", 50),
        speed_max=c.get("typing_speed_max", 150),
        api_key=_vk,
        vision_model=_vm,
        vision_base_url=_vu,
        input_mode=c.get("input_mode", "wubi"),
        mixed_threshold=c.get("mixed_threshold", 20),
        english_paste_threshold=c.get("english_paste_threshold", 50),
    )
    if ok:
        G.rate_limiter.record_reply()
        if save_memory and c.get("enable_memory", True) and contact_name:
            _chat_key, _chat_model, _chat_url = get_active_model_config(c, "chat")
            add_message_with_translation(
                contact_name, "self", text,
                api_key=_chat_key, model=_chat_model, base_url=_chat_url)
    return ok


def _disengage_web(c: dict):
    """网页平台：点一个已读会话行，取消当前会话选中。"""
    try:
        from core.web_disengage import disengage_web_chat
        res = disengage_web_chat(c)
        G.logger.info("网页平台脱钩结果: %s", res)
    except Exception as e:
        G.logger.warning("网页平台脱钩异常: %s", e)


def _generate_and_send_reply(c: dict, contact_name: str, messages, is_group: bool = False,
                               group_member_count: int = 0):
    """调用 AI 生成回复并通过 RPA 发送

    根据当前 model_mode 自动选择分离模式(generate_reply)或统一模式(generate_unified_reply)。
    返回 True 表示成功，False 表示失败或已停止
    """
    # 重检/二次回复等路径可能没有活跃回合，这里补一个
    if _tracing.current() is None:
        _tracing.start_turn(contact=contact_name, is_group=is_group,
                            trigger={"source": "generate_and_send"})
    _tracing.record("reply_path", {"entry": "generate_and_send", "is_group": is_group,
                                   "group_member_count": group_member_count})

    # 在开始前检查是否已停止
    if not G.is_running:
        G.logger.info("已收到停止信号，跳过生成回复")
        _tracing.finish("failed", reason="stopped_before_generate")
        return False

    # 当前时间（用于 AI 知道现在几点，回复时间相关问题）
    _now = datetime.now()
    _weekday = '一二三四五六日'[_now.weekday()]
    _time_info = f"{_now.year}年{_now.month}月{_now.day}日 星期{_weekday} {_now.hour}:{_now.minute:02d}"

    # 单通道人格：统一使用 system_prompt
    _sp = c.get("system_prompt", "")

    # 把当前时间和口语化指令注入 system_prompt
    _time_prefix = (
        f"[内部参考时间：{_time_info} — 这是系统时间，仅作参考。"
        f"历史对话中每条消息前有精确时间戳[年-月-日 时:分]。"
        f"回复时关于时间的表达要像真人：\n"
        f"1. 对方问现在几点/今天几号 → 用口语（\"下午三点半\"\"周三下午\"），不要报精确数据\n"
        f"2. 提到过去的聊天 → 用相对时间，不要照搬时间戳数据\n"
        f"   - 今天的事 → \"刚才\"\"中午\"\"上午\"\n"
        f"   - 1~2天内 → \"昨天\"\"前天\"\n"
        f"   - 本周内 → \"周一\"\"周三下午\"（可以具体到星期几+时段）\n"
        f"   - 上周/前几周 → \"上周\"\"上周三\"\"大概一周前\"\n"
        f"   - 上个月/几个月前 → \"上个月\"\"大概两个月前\"\n"
        f"   - 去年/更久 → \"去年\"\"去年十月份左右\"（记得月份就行，别精确到日）\n"
        f"3. 自然人不会记得每件事的精确日期，但也别太模糊。大概记住\"什么时候的事\"就够真实了\n"
        f"4. 如果对方反复追问好几次，或者这件事比较重要需要确认具体日期 → 可以给出准确的年月日，精确到天就行，比如\"去年10月15号\"\"上周三，4月30号\"，但不要报出时和分]"
    )
    if _sp:
        if "内部参考时间" not in _sp[:30]:
            _sp = f"{_time_prefix}\n{_sp}"
    else:
        _sp = _time_prefix

    try:
        _chat_key, _chat_model, _chat_url = get_active_model_config(c, "chat")

        # ===== 恋爱话术：抓取 → 本地过滤 → 模型评分 → 只保留 > 阈值 =====
        _candidates_report = {}
        _reference_hint = None
        _candidates = []
        try:
            from ai.script_lookup import prepare_candidates
            # 评分优先用视觉/Flash 模型：实测 7-10s，聊天 max 模型要 21-26s 且易超时
            _v_key, _v_model, _v_url = get_active_model_config(c, "vision")
            _score_model = (c.get("script_lookup_score_model") or "").strip() or _v_model or _chat_model
            if _v_model and _score_model == _v_model:
                _score_key, _score_url = _v_key, _v_url
            else:
                _score_key, _score_url = _chat_key, _chat_url
            _candidates_report = prepare_candidates(
                messages,
                is_group=is_group,
                api_key=_score_key,
                model=_score_model,
                base_url=_score_url,
            )
            _reference_hint = _candidates_report.get("reference_hint")
            _candidates = _candidates_report.get("selected") or []
            if _candidates:
                G.logger.info("话术候选 %d 组通过评分（门槛 >%.2f），作为优先参考素材",
                              len(_candidates), _candidates_report.get("threshold", 0.85))
            elif _candidates_report.get("score_error"):
                G.logger.warning("话术评分失败，本轮不放候选素材: %s",
                                 _candidates_report.get("score_error"))
            else:
                G.logger.info("无话术候选通过评分，走普通 AI 回复")
        except Exception as e:
            G.logger.warning("话术候选获取/评分失败: %s", e)
            _candidates_report = {"error": str(e)}
            _reference_hint = None

        # ===== 发送前门禁：AI 怀疑 / 阶段与边界 =====
        _state = {}
        _latest_other = _latest_other_from_memory(contact_name, is_group=is_group)
        _recent_self = _recent_self_messages(contact_name, is_group=is_group)
        try:
            from ai.contact_state import get_state
            _state = {} if is_group else get_state(contact_name)
        except Exception as e:
            G.logger.debug("读取联系人状态失败: %s", e)

        # 对方已经在试探“你是不是 AI/机器人”：继续自动回复会越描越黑，转人工。
        if (not is_group and c.get("ai_suspicion_handoff", True) and _latest_other):
            try:
                from ai.reply_guard import detect_ai_suspicion
                if detect_ai_suspicion(_latest_other):
                    G.logger.warning(
                        "联系人「%s」在试探是否为 AI，暂停自动回复并转人工: %s",
                        contact_name, _latest_other[:60])
                    _AI_HANDOFF_CONTACTS.add(contact_name)
                    if _is_web_config(c):
                        _disengage_web(c)
                    _tracing.finish("skipped", reason="ai_suspicion_handoff")
                    return False
            except Exception as e:
                G.logger.debug("AI 怀疑检测失败: %s", e)

        # 候选按关系阶段/边界过滤；全部被过滤时不再强制采用。
        if _reference_hint:
            try:
                from ai.reply_guard import filter_candidates
                _hint_cands = list(_reference_hint.get("candidates") or [])
                _kept, _dropped = filter_candidates(_hint_cands, _state, _latest_other)
                if _dropped:
                    G.logger.info(
                        "候选阶段门禁丢弃 %d 条: %s",
                        len(_dropped), [d.get("gate_dropped") for d in _dropped])
                if _kept:
                    _reference_hint = dict(_reference_hint)
                    _reference_hint["candidates"] = _kept
                    _candidates = _kept
                else:
                    G.logger.info("候选全部被阶段门禁过滤，本轮按上下文自由生成")
                    _reference_hint = None
                    _candidates = []
                _candidates_report = dict(_candidates_report or {})
                _candidates_report["gate"] = {
                    "kept": [x.get("lines") for x in _kept],
                    "dropped": [{"lines": d.get("lines"),
                                 "reasons": d.get("gate_dropped")} for d in _dropped],
                }
            except Exception as e:
                G.logger.warning("候选阶段门禁失败: %s", e)

        # 本轮硬性约束（未见面 / 软拒绝 / 生病）注入 system prompt。
        _stage_warning = ""
        try:
            from ai.reply_guard import stage_warning_for_prompt
            _stage_warning = stage_warning_for_prompt(_state, _latest_other)
            if _stage_warning:
                _sp = f"{_sp}\n{_stage_warning}"
                G.logger.info("已注入本轮阶段约束（最新对方消息: %s）", _latest_other[:40])
        except Exception as e:
            G.logger.debug("生成阶段约束失败: %s", e)

        # ===== 恋爱军师技能：仅私聊 + 模式启用时加载 =====
        _skill_core = ""
        _skill_reference = ""
        _skill_enabled = False
        try:
            from ai.chat_modes import is_skill_enabled
            _skill_enabled = is_skill_enabled()
        except Exception as e:
            G.logger.warning("恋爱军师技能开关读取失败: %s", e)
        _skill_active = _skill_enabled and not is_group
        if _skill_active:
            try:
                from ai.skill_loader import build_skill_prompt
                _skill = build_skill_prompt(messages, is_group=is_group)
                _skill_core = _skill.get("core", "")
                _skill_reference = _skill.get("reference", "")
            except Exception as e:
                G.logger.warning("恋爱军师技能加载失败: %s", e)

        _tracing.record("candidates", _candidates_report)
        _tracing.record("skill", {
            "enabled": _skill_enabled,
            "active": _skill_active,
            "core": _skill_core,
            "reference": _skill_reference,
        })

        # ===== 统一模式（全模态）：截图 + 一次API完成识别+回复 =====
        # 有候选素材或启用恋爱军师时走文本生成，才能把参考素材带进提示词
        _use_unified = (c.get("model_mode") == "unified"
                        and not _reference_hint and not _skill_active)
        _tracing.record("mode", {
            "model_mode": c.get("model_mode"),
            "selected": "unified" if _use_unified else "text",
            "unified_blocked_by": (
                ["candidates"] if _reference_hint else []
            ) + (["mentor_skill"] if _skill_active else []),
        })
        _tracing.set_mode("unified" if _use_unified else "text")
        if _use_unified:
            _unified_result = _handle_unified_mode(
                c,
                contact_name=contact_name,
                is_group=is_group,
                my_name=c.get("my_display_name", ""),
                group_member_count=group_member_count,
                messages=messages,
            )
            if not _unified_result or not _unified_result.get("reply"):
                G.logger.warning("全模态统一调用未生成回复")
                return False
            reply = _unified_result.get("reply")
        # ===== 分离模式：纯文本AI生成回复 =====
        else:
            _reply_kwargs = dict(
                messages=messages,
                api_key=_chat_key,
                model=_chat_model,
                base_url=_chat_url,
                system_prompt=_sp,
                contact_name=contact_name,
                enable_memory=c.get("enable_memory", True),
                memory_max_context=c.get("memory_max_context", 50),
                context_max_messages=c.get("context_max_messages", 50),
                reply_language=c.get("reply_language", "chinese"),
                product_recommend_enabled=c.get("product_recommend_enabled", False),
                products=c.get("products", []),
                max_chinese_reply_len=c.get("max_chinese_reply_len", 2000),
                max_english_reply_len=c.get("max_english_reply_len", 3000),
                is_group=is_group,
                my_name=c.get("my_display_name", ""),
                group_member_count=group_member_count,
                temperature=c.get("temperature"),
                banned_words=c.get("banned_words", []) if c.get("banned_words_enabled", False) else [],
                banned_words_mode=c.get("banned_words_mode", "exact"),
                banned_words_action=c.get("banned_words_action", "star"),
                reference_hint=_reference_hint,
                skill_core=_skill_core or None,
                skill_reference=_skill_reference or None,
            )
            reply = generate_reply(**_reply_kwargs)

        # ===== 发送前阶段门禁：违反则去掉候选、加硬约束重生成一次 =====
        try:
            from ai.reply_guard import check_reply
            _guard = check_reply(reply, _state, _latest_other, recent_self=_recent_self)
            _tracing.record("stage_gate", _guard)
            if not _guard.get("ok"):
                G.logger.warning("回复触发阶段门禁: %s -> %s",
                                 _guard.get("reasons"), reply)
                _retry_reply = None
                if not _use_unified:
                    _retry_kwargs = dict(_reply_kwargs)
                    _retry_kwargs["reference_hint"] = None
                    _retry_kwargs["system_prompt"] = (
                        f"{_sp}\n{_stage_warning}" if _stage_warning else _sp
                    )
                    _retry_reply = generate_reply(**_retry_kwargs)
                _retry_guard = (
                    check_reply(_retry_reply, _state, _latest_other, recent_self=_recent_self)
                    if _retry_reply else {"ok": False, "reasons": ["empty_retry"]}
                )
                _tracing.record("stage_gate_retry", _retry_guard)
                if _retry_reply and _retry_guard.get("ok"):
                    reply = _retry_reply
                    _guard = _retry_guard
                else:
                    G.logger.warning("重生成仍触发阶段门禁，放弃发送: %s",
                                     _retry_guard.get("reasons"))
                    _tracing.finish("failed", reason="stage_gate_blocked")
                    return False
        except Exception as e:
            G.logger.warning("阶段门禁检查失败（放行）: %s", e)

        # ===== 链路：风格 / 候选采用度 =====
        try:
            from ai import reply_quality
            _quality = reply_quality.analyze_reply(reply, _candidates, messages)
            _tracing.record("style_check", _quality["style"])
            _tracing.record("adoption", _quality["adoption"])
            _tracing.record("chat_rhythm", _quality["chat_rhythm"])
        except Exception as e:
            G.logger.warning("回复质量分析失败: %s", e)
    except Exception as e:
        G.logger.error("生成回复失败: %s", e)
        _tracing.finish("failed", reason=f"generate_exception: {e}")
        return False

    if not reply:
        G.logger.warning("模型未生成可用回复")
        _tracing.finish("failed", reason="empty_reply")
        return False

    # 发送前再次检查是否已停止
    if not G.is_running:
        G.logger.info("已收到停止信号，取消发送回复")
        _tracing.finish("failed", reason="stopped_before_send")
        return False

    _lines_to_send = [reply]
    G.logger.info("开始发送回复: %s", " / ".join(_lines_to_send)[:80])
    _vision_key, _vision_model, _vision_url = get_active_model_config(c, "vision")
    _sent_lines = []
    _send_records = []
    for _line_idx, _line in enumerate(_lines_to_send):
        if not G.is_running:
            G.logger.info("已收到停止信号，取消剩余回复")
            break
        _ok_line = G.rpa_executor.send_message(
            _line,
            speed_min=c.get("typing_speed_min", 50),
            speed_max=c.get("typing_speed_max", 150),
            api_key=_vision_key,
            vision_model=_vision_model,
            vision_base_url=_vision_url,
            input_mode=c.get("input_mode", "wubi"),
            mixed_threshold=c.get("mixed_threshold", 20),
            english_paste_threshold=c.get("english_paste_threshold", 50),
        )
        G.logger.info("rpa_executor.send_message 返回: %s (%d/%d)",
                      _ok_line, _line_idx + 1, len(_lines_to_send))
        _send_records.append({"index": _line_idx, "ok": bool(_ok_line), "text": _line})
        if not _ok_line:
            break
        _sent_lines.append(_line)
        if _line_idx < len(_lines_to_send) - 1:
            time.sleep(random.uniform(0.6, 1.0))
    ok = bool(_sent_lines)
    if ok and len(_sent_lines) < len(_lines_to_send):
        G.logger.warning("部分气泡发送失败: %d/%d", len(_sent_lines), len(_lines_to_send))
    _tracing.record("send", {
        "bubbles": _lines_to_send,
        "results": _send_records,
        "sent": len(_sent_lines),
        "partial": bool(ok and len(_sent_lines) < len(_lines_to_send)),
    })
    
    if ok:
        # 网页平台：发送成功后才把对方消息标记为已回复
        if _is_web_config(c):
            try:
                for _m in messages:
                    if _m.get("role") == "other" and str(_m.get("content", "")).strip():
                        mark_message_replied(
                            contact_name, str(_m["content"]).strip(),
                            is_group=is_group)
            except Exception as e:
                G.logger.warning("网页消息标记已回复失败: %s", e)

        _chat_key2, _chat_model2, _chat_url2 = get_active_model_config(c, "chat")
        if c.get("enable_memory", True) and _sent_lines:
            G.logger.debug("回复成功，保存回复内容到记忆...")
            for _line in _sent_lines:
                if is_group:
                    add_group_message(contact_name, "self", _line,
                        api_key=_chat_key2,
                        model=_chat_model2,
                        base_url=_chat_url2,
                        source="bot")
                else:
                    add_message_with_translation(contact_name, "self", _line,
                        api_key=_chat_key2,
                        model=_chat_model2,
                        base_url=_chat_url2,
                        source="bot")
            G.logger.debug("回复内容保存完成")
        _schedule_state_update(contact_name, c, is_group=is_group)
        G.rate_limiter.record_reply()
        G.logger.info("自动回复成功: %s", " / ".join(_sent_lines))
        _tracing.record("side_effects", {
            "memory": bool(c.get("enable_memory", True)),
            "mark_replied": bool(_is_web_config(c)),
            "rate_limiter": True,
        })
        _tracing.finish("partial" if len(_sent_lines) < len(_lines_to_send) else "sent",
                        final_reply=" / ".join(_sent_lines))
        return True

    G.logger.error("自动回复发送失败")
    _tracing.finish("failed", reason="send_failed")
    return False


def process_message():
    """核心处理流程
    
    架构设计：
      - 正常状态由 MessageMonitor 持续轮询 HandleCount（每秒一次）
      - 收到信号后触发此函数，暂停监控（避免自身操作产生噪音）
      - 批量处理完所有未读后，立刻恢复监控
    """
    with G.processing_lock:
        G.processing = True

    if not G.window_helper.is_im_running():
        G.logger.error("目标软件未运行")
        _tracing.start_turn(trigger={"source": "process"})
        _tracing.finish("skipped", reason="im_not_running")
        with G.processing_lock:
            G.processing = False
        return

    # ★ 多窗口：确保 active_hwnd 对应的窗口激活到前台
    active_hwnd = G.window_helper.get_active_hwnd()
    if active_hwnd:
        G.logger.info("激活目标微信窗口: hwnd=%s", active_hwnd)
        G.window_helper.bring_to_front(active_hwnd)
    else:
        # 无 active_hwnd 时，激活默认找到的窗口
        hwnd = G.window_helper.find_im_window()
        if hwnd:
            G.window_helper.bring_to_front(hwnd)

    from config_manager import get_config
    c = get_config()
    config_error = _validate_ai_config(c)
    if config_error:
        G.logger.error(config_error)
        _tracing.start_turn(trigger={"source": "process"})
        _tracing.finish("skipped", reason=f"config_error: {config_error}")
        with G.processing_lock:
            G.processing = False
        return

    G.monitor.pause(active_hwnd)  # 双保险：确保暂停当前窗口的监控
    G.rate_limiter.lock_messages()
    G.logger.info("开始自动回复流程")

    time.sleep(random.uniform(0.25, 0.8))

    try:
        can_reply, reason = G.rate_limiter.can_reply(check_lock=False)
        if not can_reply:
            G.logger.info("本次跳过回复: %s", reason)
            _tracing.start_turn(trigger={"source": "process"})
            _tracing.finish("skipped", reason=f"rate_limited: {reason}")
            return

        G.logger.info("[诊断] rate_limiter.can_reply 通过，进入批量处理循环")

        max_rounds = int(c.get("max_contacts_per_round", 5) or 5)
        contacts_handled = 0
        check_mode = False
        stay_on_current = False
        handled_any = False
        total_replies = 0
        MAX_TOTAL_REPLIES = 15
        fallback_retries = 0
        MAX_FALLBACK_RETRIES = 3

        # ========== 批量处理现有未读 ==========
        G.logger.info("[诊断] 进入 while 循环，contacts_handled=%d", contacts_handled)
        while contacts_handled < max_rounds:
            if not G.is_running:
                G.logger.info("收到停止信号，退出处理")
                break

            if not check_mode:
                G.logger.info("[诊断] 准备调用 _open_first_unread_chat()")
                if not _open_first_unread_chat():
                    G.logger.info("本轮未检测到未读会话")
                    break
                G.logger.info("[诊断] _open_first_unread_chat() 返回成功")
                contacts_handled += 1
                G.logger.info("===== 处理第 %d/%d 个未读会话 =====", contacts_handled, max_rounds)
                stay_on_current = False

            G.logger.info("[诊断] 准备调用 _recognize_current_chat()")

            # ===== 统一模式与分离模式共享识别步骤 =====
            # 统一模式也先做 OCR 识别联系人信息，以便：
            # 1. 注入记忆和群聊上下文到 AI 请求
            # 2. 执行群聊过滤、白名单、转人工、刷屏等逻辑
            _platform_cfg = (c.get("platforms", {}) or {}).get(
                c.get("active_platform", ""), {}) or {}
            _is_web = (
                (_platform_cfg.get("message_recognition", {}) or {}).get("method") == "raw_vision"
                or (_platform_cfg.get("message_detection", {}) or {}).get("method") == "unread_poll"
            )

            _tracing.start_turn(trigger={
                "source": "unread_loop",
                "hwnd": active_hwnd,
                "platform": c.get("active_platform", ""),
                "is_web": _is_web,
            })
            _rec_t0 = time.time()
            result = _recognize_current_chat(c)
            G.logger.info("[诊断] _recognize_current_chat 返回: %s", "有结果" if result else "None")
            if not result:
                G.logger.warning("当前会话识别失败，尝试下一个")
                _tracing.finish("skipped", reason="recognition_failed",
                                elapsed_ms=int((time.time() - _rec_t0) * 1000))
                if _is_web:
                    # 识别失败也要脱钩，避免会话保持打开导致后续新消息不出角标
                    _disengage_web(c)
                check_mode = False
                stay_on_current = False
                continue

            contact_name = result.get("contact_name") or "未知联系人"
            messages = result.get("messages") or []
            is_group = result.get("is_group", False)
            group_member_count = result.get("group_member_count", 0) or 0
            G.current_unread_contact = contact_name
            _tracing.set_contact(
                contact_name,
                platform=c.get("active_platform", ""),
                is_group=is_group,
                group_member_count=group_member_count,
            )
            _tracing.record("recognition", {
                "contact": contact_name,
                "is_group": is_group,
                "group_member_count": group_member_count,
                "has_message": result.get("has_message"),
                "recognition_empty": result.get("recognition_empty"),
                "elapsed_ms": int((time.time() - _rec_t0) * 1000),
                "messages": messages,
            })

            # 网页平台的临时跳过名单（例如测试时只回复某个人）
            if _is_web:
                _skip_contacts = [
                    s for s in (_platform_cfg.get("skip_contacts", []) or []) if s
                ]
                if any(s in contact_name for s in _skip_contacts):
                    G.logger.info("网页会话「%s」在跳过名单中，不自动回复", contact_name)
                    if c.get("enable_memory", True) and messages:
                        _save_messages(c, contact_name, messages, is_group=False)
                    _tracing.finish("skipped", reason="skip_contacts")
                    _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

            _cooldown = None
            _unread_key = ""
            if _is_web:
                from core.conversation_cooldown import (
                    get_cooldown, get_reply_pacer, web_other_signature,
                )
                _cooldown = get_cooldown()
                _pacer = get_reply_pacer()
                _unread_key = G.current_unread_key or contact_name
                _other_msgs = [m for m in messages if m.get("role") == "other"]
                _has_message = bool(result.get("has_message", bool(messages)))

                # 已转人工的联系人：本次进程内不再自动回复，避免反复触发。
                if contact_name in _AI_HANDOFF_CONTACTS:
                    G.logger.info("联系人「%s」已转人工，跳过自动回复", contact_name)
                    if c.get("enable_memory", True) and messages:
                        _save_messages(c, contact_name, messages, is_group=False)
                    _cooldown.record_replied(_unread_key)
                    _tracing.finish("skipped", reason="ai_suspicion_handoff")
                    _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

                # 语音转文字失败/转写不可用：不猜内容，发固定兜底
                if result.get("voice_unreadable"):
                    G.logger.info("网页会话「%s」语音转文字失败，发送固定兜底", contact_name)
                    if c.get("enable_memory", True) and messages:
                        _save_messages(c, contact_name, messages, is_group=False)
                    _fixed_text = "我这会儿不方便听语音，打字跟我说吧～"
                    _fb_ok = _send_fixed_reply(
                        c, contact_name,
                        _fixed_text,
                        save_memory=False)
                    if _fb_ok:
                        _cooldown.record_replied(_unread_key)
                        _WEB_LAST_OTHER_SIG[contact_name] = web_other_signature(messages)
                    _tracing.record("send", {
                        "bubbles": [_fixed_text],
                        "fixed": True,
                        "sent": 1 if _fb_ok else 0,
                    })
                    _tracing.finish("sent" if _fb_ok else "failed",
                                    reason=None if _fb_ok else "fixed_reply_failed",
                                    final_reply=_fixed_text if _fb_ok else None)
                    _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

                # 没有对方文本消息 / 最新一条不是对方消息 → 不回复，累计冷却计数
                if not _has_message or not _other_msgs or messages[-1].get("role") != "other":
                    if result.get("recognition_empty"):
                        G.logger.warning(
                            "网页会话「%s」连续多次识别为空或最新不是对方消息，"
                            "按识别失败处理，不计入无新消息冷却", contact_name)
                        _tracing.finish("skipped", reason="recognition_empty")
                        _disengage_web(c)
                        check_mode = False
                        stay_on_current = False
                        continue
                    G.logger.info("网页会话「%s」没有新的对方文本消息，跳过并计数", contact_name)
                    _cooldown.record_no_new(_unread_key)
                    _tracing.finish("skipped", reason="no_new_other_message")
                    _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

                # 用“对方消息序列”判断是否与上次已回复的完全相同；
                # 不再按单条内容去重，避免重复短消息（是的/哈哈）被误判。
                _web_sig = web_other_signature(messages)
                if _WEB_LAST_OTHER_SIG.get(contact_name) == _web_sig:
                    G.logger.info("网页会话「%s」的对方消息与上次已回复相同，跳过并计数", contact_name)
                    _cooldown.record_no_new(_unread_key)
                    _tracing.finish("skipped", reason="duplicate_other_signature")
                    _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

                # 群聊开关检查
            if is_group and not c.get("enable_group_reply", True):
                G.logger.info("群聊回复已关闭，跳过群聊「%s」", contact_name)
                if c.get("enable_memory", True):
                    _save_messages(c, contact_name, messages, is_group=True)
                _tracing.finish("skipped", reason="group_reply_disabled")
                check_mode = False
                stay_on_current = False
                continue

            # 群聊专属过滤
            if is_group:
                _my_name = c.get("my_display_name", "").strip()
                _at_always = c.get("group_reply_at_always", True)
                _group_mode = c.get("group_reply_mode", "smart")
                _whitelist = c.get("group_reply_whitelist", []) or []

                _last_sender = ""
                for m in reversed(messages):
                    if m.get("role") == "other":
                        _last_sender = str(m.get("sender", "")).strip()
                        break

                _is_at_me = _is_directed_at_me(messages, _my_name)

                if _group_mode == "all":
                    G.logger.info("群聊all模式：全部回复，跳过过滤")

                elif _whitelist or _group_mode == "direct":
                    if _whitelist and _last_sender and _last_sender not in _whitelist:
                        if _at_always and _is_at_me:
                            G.logger.info("群聊：「%s」不在白名单但@我了且特权开，放行", _last_sender)
                        else:
                            G.logger.info("群聊白名单过滤：发送者「%s」不在白名单中，跳过", _last_sender)
                            if c.get("enable_memory", True) and contact_name:
                                _save_messages(c, contact_name, messages, is_group=True)
                            _tracing.finish("skipped", reason="group_sender_not_whitelisted")
                            check_mode = False
                            stay_on_current = False
                            continue
                    elif _group_mode == "direct" and not _is_at_me:
                        G.logger.info("群聊direct模式：无人@我，跳过")
                        if c.get("enable_memory", True) and contact_name:
                            _save_messages(c, contact_name, messages, is_group=True)
                        _tracing.finish("skipped", reason="group_no_mention")
                        check_mode = False
                        stay_on_current = False
                        continue
                    else:
                        if _whitelist:
                            G.logger.info("群聊白名单：发送者「%s」在白名单中，放行", _last_sender)
                        else:
                            G.logger.info("群聊direct模式：检测到@消息，放行")

                else:
                    if _is_at_me and _at_always:
                        G.logger.info("群聊：检测到@消息或直接对话，走特权通道")
                    else:
                        _group_rate = c.get("group_reply_rate", 0.3)
                        if random.random() > _group_rate:
                            G.logger.info("群聊概率过滤，跳过（rate=%.2f）", _group_rate)
                            if c.get("enable_memory", True) and contact_name:
                                _save_messages(c, contact_name, messages, is_group=True)
                            _tracing.finish("skipped", reason="group_rate_skipped",
                                            rate=_group_rate)
                            check_mode = False
                            stay_on_current = False
                            continue

            other_msgs = [m for m in messages if m.get("role") == "other"]
            if other_msgs:
                G.spam_tracker.record(contact_name, other_msgs)

            if check_mode:
                has_new_msg = any(m.get("role") == "other" for m in messages)
                if has_new_msg:
                    G.logger.info("检测到当前联系人有新消息，优先回复 (%d 条)", len(messages))
                    stay_on_current = True
                else:
                    G.logger.info("当前联系人无新消息，移到下一个")
                    _tracing.finish("skipped", reason="check_mode_no_new")
                    check_mode = False
                    stay_on_current = False
                    continue

            G.logger.info("当前会话: %s，识别到 %d 条消息", contact_name, len(messages))

            # 新联系人自动获取联系ID
            G.logger.info("[联系ID] 检查条件: auto_fetch=%s, name=%s, has_cid=%s",
                       c.get("auto_fetch_contact_id", False),
                       contact_name,
                       bool(get_contact_id(contact_name)) if contact_name else "N/A")
            if is_group:
                G.logger.info("[联系ID] 当前为群聊，跳过自动获取联系ID")
            if (c.get("auto_fetch_contact_id", False) and
                    not is_group and
                    contact_name and contact_name != "未知联系人" and
                    not get_contact_id(contact_name)):
                G.logger.info("新联系人「%s」不在记忆中且无联系ID，尝试自动获取", contact_name)
                _try_fetch_contact_id(c, contact_name)

            # 私聊白名单过滤
            if not is_group:
                _private_whitelist = c.get("private_reply_whitelist", []) or []
                if _private_whitelist and contact_name and contact_name not in _private_whitelist:
                    G.logger.info("私聊白名单过滤：联系人「%s」不在白名单中，只记录消息", contact_name)
                    if c.get("enable_memory", True) and contact_name:
                        _save_messages(c, contact_name, messages, is_group=False)
                    _tracing.finish("skipped", reason="private_not_whitelisted")
                    if _is_web:
                        _disengage_web(c)
                    check_mode = False
                    stay_on_current = False
                    continue

            # 转人工检测
            transfer_result = check_need_transfer(messages, contact_name, c)
            if transfer_result:
                G.logger.info(
                    "转人工触发! 联系人: %s, 方式: %s, 原因: %s",
                    contact_name, transfer_result["trigger"], transfer_result["reason"]
                )
                if c.get("enable_memory", True) and contact_name:
                    _save_messages(c, contact_name, messages, is_group=is_group)
                _tracing.finish("skipped", reason="human_transfer",
                                trigger=transfer_result.get("trigger"))
                if _is_web:
                    _disengage_web(c)
                check_mode = False
                stay_on_current = False
                continue

            should_reply_flag, reason = _should_reply(messages)
            if not should_reply_flag:
                G.logger.info("会话 %s 本次不回复: %s", contact_name, reason)
                if c.get("enable_memory", True) and contact_name:
                    _save_messages(c, contact_name, messages, is_group=is_group)
                _tracing.finish("skipped", reason=f"should_reply: {reason}")
                if _is_web:
                    _disengage_web(c)
                if stay_on_current:
                    check_mode = True
                    time.sleep(0.4)
                    continue
                else:
                    check_mode = False
                    continue

            # 跨轮次刷屏检测
            is_spam, spam_text, spam_count, in_cooldown = G.spam_tracker.is_spamming(contact_name)
            if is_spam:
                if in_cooldown:
                    G.logger.info("刷屏冷却中: 联系人「%s」仍在冷却期，跳过回复", contact_name)
                else:
                    G.logger.info("刷屏检测触发: 联系人「%s」在 %ds 内重复发送「%s」共 %d 次（阈值 %d），进入冷却 %ds",
                                contact_name, G.spam_tracker.window_seconds, spam_text, spam_count,
                                G.spam_tracker.threshold, G.spam_tracker.cooldown_seconds)
                _tracing.finish("skipped",
                                reason="spam_cooldown" if in_cooldown else "spam_detected",
                                spam_text=spam_text, spam_count=spam_count)
                if c.get("enable_memory", True) and contact_name:
                    _save_messages(c, contact_name, messages, is_group=is_group)
                if _is_web:
                    _disengage_web(c)
                check_mode = False
                continue

            # 黑名单检查 + 回复
            if should_auto_reply(contact_name):
                if c.get("enable_memory", True) and contact_name:
                    # 把整个 OCR 窗口交给 merge：它会用记忆做序列对齐，
                    # 只追加新消息，并顺带把人工发送的 self 消息入库。
                    # 只看 unreplied 会丢掉人工消息和对齐锚点。
                    _save_messages(c, contact_name, messages, is_group=is_group,
                                   mark_replied=not _is_web)

                # ===== 统一模式（全模态）：截图 + 一次API完成识别+回复 =====
                if c.get("model_mode") == "unified":
                    _unified_result = _handle_unified_mode(
                        c,
                        contact_name=contact_name,
                        is_group=is_group,
                        my_name=c.get("my_display_name", ""),
                        group_member_count=group_member_count,
                    )
                    if not _unified_result:
                        G.logger.warning("全模态统一调用失败，跳过")
                        _tracing.finish("failed", reason="unified_call_failed")
                        reply_ok = False
                    else:
                        reply_text = _unified_result.get("reply")
                        if not reply_text:
                            G.logger.warning("全模态调用未生成回复，跳过")
                            _tracing.finish("failed", reason="unified_empty_reply")
                            reply_ok = False
                        else:
                            G.logger.info("全模态统一调用: contact=%s, is_group=%s, reply长度=%d",
                                           contact_name, is_group, len(reply_text))
                            try:
                                from ai import reply_quality
                                _quality = reply_quality.analyze_reply(reply_text, [], messages)
                                _tracing.record("style_check", _quality["style"])
                                _tracing.record("adoption", _quality["adoption"])
                                _tracing.record("chat_rhythm", _quality["chat_rhythm"])
                            except Exception as e:
                                G.logger.warning("回复质量分析失败: %s", e)
                            # 发送回复
                            _vision_key, _vision_model, _vision_url = get_active_model_config(c, "vision")
                            _send_ok = G.rpa_executor.send_message(
                                reply_text,
                                speed_min=c.get("typing_speed_min", 50),
                                speed_max=c.get("typing_speed_max", 150),
                                api_key=_vision_key,
                                vision_model=_vision_model,
                                vision_base_url=_vision_url,
                                input_mode=c.get("input_mode", "wubi"),
                                mixed_threshold=c.get("mixed_threshold", 20),
                                english_paste_threshold=c.get("english_paste_threshold", 50),
                            )
                            _tracing.record("send", {
                                "bubbles": [reply_text],
                                "sent": 1 if _send_ok else 0,
                            })
                            if _send_ok:
                                G.rate_limiter.record_reply()
                                G.logger.info("全模态自动回复成功: %s", reply_text[:50])
                                # 保存回复到记忆（使用实际调用的模型配置）
                                if c.get("enable_memory", True) and contact_name:
                                    _multi_key_s, _multi_model_s, _multi_url_s = get_active_model_config(c, "chat")
                                    if is_group:
                                        add_group_message(contact_name, "self", reply_text,
                                            api_key=_multi_key_s, model=_multi_model_s, base_url=_multi_url_s,
                                            source="bot")
                                    else:
                                        add_message_with_translation(contact_name, "self", reply_text,
                                            api_key=_multi_key_s, model=_multi_model_s, base_url=_multi_url_s,
                                            source="bot")
                                    _schedule_state_update(contact_name, c, is_group=is_group)
                                _tracing.record("side_effects", {
                                    "memory": bool(c.get("enable_memory", True)),
                                    "rate_limiter": True,
                                })
                                _tracing.finish("sent", final_reply=reply_text)
                                reply_ok = True
                            else:
                                G.logger.error("全模态回复发送失败")
                                _tracing.finish("failed", reason="send_failed")
                                reply_ok = False

                # ===== 分离模式（默认）：文本AI生成回复 =====
                else:
                    reply_ok = _generate_and_send_reply(c, contact_name, messages, is_group=is_group,
                                                           group_member_count=group_member_count)
            else:
                G.logger.info("联系人「%s」在黑名单中，记录消息但不自动回复", contact_name)
                if c.get("enable_memory", True) and contact_name:
                    _save_messages(c, contact_name, messages, is_group=is_group)
                _tracing.finish("skipped", reason="blacklist")
                reply_ok = False

            if _is_web and _cooldown is not None and reply_ok:
                _cooldown.record_replied(_unread_key)
                try:
                    _pacer.record_reply(contact_name)
                    _WEB_LAST_OTHER_SIG[contact_name] = _web_sig
                    if _pacer.at_limit(contact_name):
                        # 当前这条已经回复完，再冷却后续消息；
                        # 用会话身份指纹，轮询会在点开前跳过并保留角标
                        _identity = G.current_unread_identity or _unread_key
                        _cooldown.force_cooldown(_identity, 600)
                        G.logger.info(
                            "网页会话「%s」已达 %d 次/10 分钟，当前消息已回复，后续消息冷却 600 秒",
                            contact_name, _pacer.max_replies)
                except Exception:
                    pass

            # 网页平台：无论回复成功、失败还是黑名单跳过，离开时都脱钩，
            # 让刚处理的会话重新具备“未读角标”能力
            if _is_web:
                _disengage_web(c)

            handled_any = True
            total_replies += 1

            if total_replies >= MAX_TOTAL_REPLIES:
                G.logger.info("已达单次任务回复上限 (%d次)，退出处理", MAX_TOTAL_REPLIES)
                break

            # 回复后二次检测（网页平台已改用“脱钩 + 角标轮询”，不再复用旧循环）
            recheck_enabled = c.get("recheck_after_reply", True)
            if _is_web:
                recheck_enabled = False
            if reply_ok and recheck_enabled:
                while True:
                    G.logger.info("回复成功，等待后检测对方是否有新消息...")
                    time.sleep(random.uniform(0.5, 0.8))

                    re_result = _recognize_current_chat(c)
                    if not re_result:
                        G.logger.info("二次检测识别失败，退出")
                        break

                    re_messages = re_result.get("messages") or []

                    latest_other = None
                    for m in reversed(re_messages):
                        if m.get("role") == "other":
                            latest_other = m
                            break

                    if not latest_other:
                        G.logger.info("当前聊天框无对方消息，退出二次检测")
                        break

                    unreplied = find_unreplied_messages(contact_name, [latest_other], is_group=is_group)

                    if unreplied:
                        if c.get("enable_memory"):
                            _save_messages(c, contact_name, [latest_other], is_group=is_group, mark_replied=True)
                        G.logger.info("检测到「%s」对方有新消息，回复最新一条", contact_name)

                        should_auto = should_auto_reply(contact_name)
                        if should_auto:
                            reply_ok = _generate_and_send_reply(c, contact_name, [latest_other], is_group=is_group,
                                                                   group_member_count=group_member_count)
                            total_replies += 1
                            if not reply_ok:
                                G.logger.info("二次检测回复失败，退出二次检测循环")
                                break
                            if total_replies >= MAX_TOTAL_REPLIES:
                                G.logger.info("已达单次任务回复上限 (%d次)，退出二次检测", MAX_TOTAL_REPLIES)
                                break
                            continue
                        else:
                            G.logger.info("联系人「%s」在黑名单中，退出二次检测", contact_name)
                            break
                    else:
                        # 再等一次复检，防止消息延迟未渲染
                        G.logger.info("对方最新消息已标记已回复，等待后复检...")
                        time.sleep(random.uniform(0.5, 0.8))
                        re_result2 = _recognize_current_chat(c)
                        if re_result2:
                            re_messages2 = re_result2.get("messages") or []
                            latest_other2 = None
                            for m2 in reversed(re_messages2):
                                if m2.get("role") == "other":
                                    latest_other2 = m2
                                    break
                            if latest_other2:
                                unreplied2 = find_unreplied_messages(contact_name, [latest_other2], is_group=is_group)
                                if unreplied2:
                                    if c.get("enable_memory"):
                                        _save_messages(c, contact_name, [latest_other2], is_group=is_group, mark_replied=True)
                                    G.logger.info("复检检测到「%s」对方有新消息，回复最新一条", contact_name)
                                    should_auto2 = should_auto_reply(contact_name)
                                    if should_auto2:
                                        reply_ok = _generate_and_send_reply(c, contact_name, [latest_other2], is_group=is_group,
                                                                               group_member_count=group_member_count)
                                        total_replies += 1
                                        if not reply_ok:
                                            G.logger.info("复检回复失败，退出二次检测循环")
                                            break
                                        if total_replies >= MAX_TOTAL_REPLIES:
                                            G.logger.info("已达单次任务回复上限 (%d次)，退出二次检测", MAX_TOTAL_REPLIES)
                                            break
                                        continue
                        G.logger.info("复检确认无新消息，退出二次检测")
                        break
            else:
                pass  # 回复失败或未开启二次检测

            # 兜底检测
            if contacts_handled >= max_rounds:
                G.logger.info("已达联系人处理上限，跳过兜底检测")
            elif total_replies >= MAX_TOTAL_REPLIES:
                G.logger.info("已达回复上限，跳过兜底检测")
            elif not c.get("chat_button_fallback", True):
                G.logger.info("聊天按钮兜底检测已关闭，跳过")
            else:
                hwnd2 = G.window_helper.find_im_window()
                contact_rect2 = G.window_helper.get_contact_list_rect(hwnd2) if hwnd2 else None
                _dpi2 = G.window_helper.get_dpi_scale(hwnd2) if hwnd2 else 1.0
                if contact_rect2 and G.red_dot_detector.detect(contact_rect2, dpi_scale=_dpi2):
                    G.logger.info("兜底检测：联系栏仍有红点，继续处理下一个联系人")
                    continue
                chat_btn = G.window_helper.get_chat_button_rect(hwnd2) if hwnd2 else None
                if chat_btn and G.red_dot_detector.detect_chat_button_dot(chat_btn):
                    fallback_retries += 1
                    if fallback_retries > MAX_FALLBACK_RETRIES:
                        G.logger.info("兜底检测：已达最大重试次数 (%d)，退出", MAX_FALLBACK_RETRIES)
                        break
                    cb_x1, cb_y1, cb_x2, cb_y2 = chat_btn
                    cx = random.randint(cb_x1 + 3, cb_x2 - 3)
                    cy = random.randint(cb_y1 + 3, cb_y2 - 3)
                    G.logger.info("兜底检测：联系栏无红点，聊天按钮有红点，双击定位 (第%d次)", fallback_retries)
                    G.rpa_executor.click_at(cx, cy)
                    time.sleep(random.uniform(0.08, 0.15))
                    G.rpa_executor.click_at(cx, cy, move=False)
                    time.sleep(random.uniform(0.4, 0.7))
                    contacts_handled = 0
                    continue
                # 复检：等待后再次检测红点，防止延迟渲染漏检
                G.logger.info("兜底检测：首次未检测到红点，等待后复检...")
                time.sleep(random.uniform(0.5, 0.8))
                hwnd3 = G.window_helper.find_im_window()
                contact_rect3 = G.window_helper.get_contact_list_rect(hwnd3) if hwnd3 else None
                _dpi3 = G.window_helper.get_dpi_scale(hwnd3) if hwnd3 else 1.0
                if contact_rect3 and G.red_dot_detector.detect(contact_rect3, dpi_scale=_dpi3):
                    G.logger.info("兜底复检：联系栏发现红点，继续处理下一个联系人")
                    continue
                chat_btn3 = G.window_helper.get_chat_button_rect(hwnd3) if hwnd3 else None
                if chat_btn3 and G.red_dot_detector.detect_chat_button_dot(chat_btn3):
                    fallback_retries += 1
                    if fallback_retries > MAX_FALLBACK_RETRIES:
                        G.logger.info("兜底复检：已达最大重试次数 (%d)，退出", MAX_FALLBACK_RETRIES)
                        break
                    cb_x1, cb_y1, cb_x2, cb_y2 = chat_btn3
                    cx = random.randint(cb_x1 + 3, cb_x2 - 3)
                    cy = random.randint(cb_y1 + 3, cb_y2 - 3)
                    G.logger.info("兜底复检：聊天按钮有红点，双击定位 (第%d次)", fallback_retries)
                    G.rpa_executor.click_at(cx, cy)
                    time.sleep(random.uniform(0.08, 0.15))
                    G.rpa_executor.click_at(cx, cy, move=False)
                    time.sleep(random.uniform(0.4, 0.7))
                    contacts_handled = 0
                    continue
                G.logger.info("兜底复检：联系栏和聊天按钮均无红点，任务结束")

    except Exception as e:
        G.logger.error("处理消息异常: %s", e, exc_info=True)
        _tracing.finish("failed", reason=f"process_exception: {e}")
    finally:
        _tracing.finish("abandoned", reason="ended_without_outcome")
        G.logger.info("进入 finally 块，准备恢复监控")
        G.rate_limiter.unlock_messages()
        # ★ 只恢复当前处理窗口的监控（其他窗口一直在监听）
        active_hwnd = G.window_helper.get_active_hwnd()
        G.monitor.resume(active_hwnd)
        with G.processing_lock:
            G.processing = False
        G.logger.info("任务结束，当前窗口监控已恢复")

        # ★ 消费累积队列：如果有其他窗口的消息信号，自动触发处理
        _process_pending_signals()


def _process_pending_signals():
    """消费累积队列中的消息信号，逐个触发处理

    在 process_message 的 finally 块中调用：
    1. 检查是否有累积的其他窗口消息信号
    2. 如果有，取出第一条，设置 active_hwnd，暂停该窗口监控，启动处理
    3. 处理完后会再次调此函数，形成递归消费链
    4. 队列为空时停止

    注意：此函数在 process_message 线程内调用，不需要额外线程
    """
    signal = G.monitor.pop_pending_signal()
    if not signal:
        G.logger.debug("累积队列为空，无需处理")
        return

    hwnd, pid = signal
    G.logger.info("★ 消费累积信号: hwnd=%s pid=%s（剩余: %d）",
                   hwnd, pid, G.monitor.get_pending_count())

    # 检查窗口是否仍然有效
    if not G.window_helper.user32.IsWindow(hwnd):
        G.logger.warning("累积信号窗口 hwnd=%s 已失效，跳过", hwnd)
        # 递归处理下一条
        _process_pending_signals()
        return

    # 检查该窗口是否仍启用
    if not G.window_helper.is_hwnd_enabled(hwnd):
        G.logger.info("累积信号窗口 hwnd=%s 已禁用，跳过", hwnd)
        _process_pending_signals()
        return

    # 设置为当前处理窗口
    G.window_helper.set_active_hwnd(hwnd)
    with G.processing_lock:
        G.processing = True

    # 只暂停该窗口的监控
    G.monitor.pause(hwnd)
    G.rate_limiter.lock_messages()
    G.logger.info("累积信号触发: 开始处理窗口 hwnd=%s 的消息", hwnd)

    thread = threading.Thread(target=process_message, daemon=True)
    thread.start()

    # 看门狗
    def _watchdog(t: threading.Thread):
        t.join(timeout=480)
        if t.is_alive():
            G.logger.warning("⚠️ 累积信号处理线程超时（480s），强制恢复")
            G.rate_limiter.unlock_messages()
            with G.processing_lock:
                G.processing = False
            G.monitor.resume(hwnd)
            G.logger.info("看门狗: 累积信号处理监控已强制恢复")

    threading.Thread(target=_watchdog, args=(thread,), daemon=True).start()


def on_message_detected(handle_diff, hwnd=0, pid=0):
    """消息检测回调 — monitor 检测到 HandleCount 变化时触发

    多窗口消息累积机制：
      - 空闲时：正常触发 process_message
      - 处理中：如果是其他窗口的信号，累积到 _pending_signals 队列
      - 如果是当前正在处理的窗口的信号，忽略（已在处理中）
    """
    # ★ 多窗口过滤：如果该窗口未勾选回复，直接忽略
    if hwnd and not G.window_helper.is_hwnd_enabled(hwnd):
        G.logger.debug("窗口 hwnd=%s 未启用回复，忽略信号", hwnd)
        return

    with G.processing_lock:
        if G.processing:
            # ★ 正在处理消息时，其他窗口的信号不丢弃，累积到队列
            if hwnd and hwnd != G.monitor._processing_hwnd:
                G.monitor.add_pending_signal(hwnd, pid)
                G.logger.info("当前处理中，累积窗口 hwnd=%s pid=%s 的消息信号", hwnd, pid)
            else:
                G.logger.debug("当前处理中且同一窗口，忽略信号")
            return
        G.processing = True

    # ★ 多窗口路由：切换到触发信号的微信窗口
    if hwnd and pid:
        G.window_helper.set_active_hwnd(hwnd)
        G.logger.info("多窗口路由: 切换到 hwnd=%s pid=%s", hwnd, pid)

    # ★ 只暂停触发窗口的监控（其他窗口继续监听并累积信号）
    G.monitor.pause(hwnd)
    G.rate_limiter.lock_messages()
    G.logger.info("收到新消息信号，已暂停窗口 hwnd=%s 的监控（其他窗口继续监听）", hwnd)

    thread = threading.Thread(target=process_message, daemon=True)
    thread.start()

    # 看门狗：超时强制恢复监控
    def _watchdog(t: threading.Thread):
        t.join(timeout=480)  # 8分钟超时
        if t.is_alive():
            G.logger.warning("⚠️ 处理线程超时（480s），强制恢复监控")
            G.rate_limiter.unlock_messages()
            with G.processing_lock:
                G.processing = False
            G.monitor.resume(hwnd)
            G.logger.info("看门狗: 监控已强制恢复")

    threading.Thread(target=_watchdog, args=(thread,), daemon=True).start()


def _handle_unified_mode(c: dict, contact_name=None, is_group=False,
                         my_name="", group_member_count=0, messages=None):
    """全模态统一模式：截图 → 一次API调用完成识别+回复

    Args:
        c: 配置字典
        contact_name: 已识别的联系人名称（来自 OCR 识别），用于记忆注入
        is_group: 是否群聊
        my_name: 本机昵称
        group_member_count: 群人数

    Returns:
        dict: {"contact_name", "is_group", "messages", "reply", "group_member_count"}
        或 None（失败时）
    """
    import cv2
    from PIL import ImageGrab

    # 截取聊天窗口截图
    hwnd = G.window_helper.find_im_window()
    if not hwnd:
        G.logger.error("全模态调用：未找到目标窗口")
        return None

    chat_rect = G.window_helper.get_chat_area_rect(hwnd)
    if not chat_rect:
        G.logger.error("全模态调用：无法获取聊天区域")
        return None

    x1, y1, x2, y2 = chat_rect
    try:
        img = ImageGrab.grab(bbox=(x1, y1, x2, y2))
        img_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    except Exception as e:
        G.logger.error("全模态调用：截图失败: %s", e)
        return None

    # 调用统一API
    _multi_key, _multi_model, _multi_url = get_active_model_config(c, "chat")

    _sp = c.get("system_prompt", "")
    _now = datetime.now()
    _weekday = '一二三四五六日'[_now.weekday()]
    _time_info = f"{_now.year}年{_now.month}月{_now.day}日 星期{_weekday} {_now.hour}:{_now.minute:02d}"
    _time_prefix = (
        f"[内部参考时间：{_time_info} — 这是系统时间，仅作参考。"
        f"回复时关于时间的表达要像真人：\n"
        f"1. 对方问现在几点/今天几号 → 用口语（\"下午三点半\"\"周三下午\"），不要报精确数据\n"
        f"2. 提到过去的聊天 → 用相对时间，不要照搬时间戳数据\n"
        f"   - 今天的事 → \"刚才\"\"中午\"\"上午\"\n"
        f"   - 1~2天内 → \"昨天\"\"前天\"\n"
        f"   - 本周内 → \"周一\"\"周三下午\"\n"
        f"   - 上周/更久 → \"上周\"\"上个月\"\"去年\"\n"
        f"3. 自然人不会记得每件事的精确日期，大概记住\"什么时候的事\"就够真实了]"
    )
    if _sp:
        if "内部参考时间" not in _sp[:30]:
            _sp = f"{_time_prefix}\n{_sp}"
    else:
        _sp = _time_prefix

    try:
        result = generate_unified_reply(
            image_bgr=img_bgr,
            api_key=_multi_key,
            model=_multi_model,
            base_url=_multi_url,
            system_prompt=_sp,
            contact_name=contact_name,
            messages=messages,
            enable_memory=c.get("enable_memory", True),
            memory_max_context=c.get("memory_max_context", 50),
            reply_language=c.get("reply_language", "chinese"),
            is_group=is_group,
            my_name=my_name,
            group_member_count=group_member_count,
            temperature=c.get("temperature"),
            max_chinese_reply_len=c.get("max_chinese_reply_len", 2000),
            max_english_reply_len=c.get("max_english_reply_len", 3000),
            product_recommend_enabled=c.get("product_recommend_enabled", False),
            products=c.get("products", []),
            banned_words=c.get("banned_words", []) if c.get("banned_words_enabled", False) else [],
            banned_words_mode=c.get("banned_words_mode", "exact"),
            banned_words_action=c.get("banned_words_action", "star"),
        )
    except Exception as e:
        G.logger.error("全模态统一调用异常: %s", e)
        return None

    return result
