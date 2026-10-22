# -*- coding: utf-8 -*-
"""
Lin渊Claw - API 路由：重要消息提取、存储统计、运营报告、日志、退出
"""
import json as _json
import os
import shutil
import threading
from datetime import datetime, timedelta
from collections import Counter
from pathlib import Path
from urllib import request as _req, error as _err

from fastapi import UploadFile, File


def register_report_routes(app):
    """注册运营报告/日志/存储/提取/退出路由"""

    from config_manager import get_config
    from ai.chat_memory import (
        _MEMORY, _GROUP_MEMORY,
        get_memory_stats, get_all_contacts, get_contact_messages,
        get_group_messages_by_date, get_contact_messages_by_date,
        get_group_memory_stats, get_all_groups, get_group_messages,
    )
    import core.globals as G

    # ==================== 重要消息提取 API ====================

    @app.post("/api/memory/extract")
    async def api_extract_important(body: dict):
        contact_name = body.get("contact_name", "").strip()
        date_str = body.get("date", "").strip()
        mode = body.get("mode", "ai").strip()
        keyword = body.get("keyword", "").strip()
        is_group = bool(body.get("is_group", False))

        if not contact_name:
            return {"error": "缺少联系人名称", "messages": []}
        if not date_str:
            return {"error": "缺少日期", "messages": []}

        # 1. 按日期筛选消息
        if is_group:
            day_msgs = get_group_messages_by_date(contact_name, date_str)
        else:
            day_msgs = get_contact_messages_by_date(contact_name, date_str)
        if not day_msgs:
            return {"error": f"{date_str} 没有聊天记录", "messages": []}

        # 2. 关键词模式
        if mode == "keyword" and keyword:
            config = get_config()
            from core.app_helpers import get_active_model_config
            api_key, model, base_url = get_active_model_config(config, "chat")

            if not api_key:
                kw_lower = keyword.lower()
                filtered = []
                for m in day_msgs:
                    content = str(m.get("content", "")).lower()
                    kws = kw_lower.split()
                    if any(k in content for k in kws):
                        filtered.append(m)
                return {
                    "date": date_str, "contact": contact_name,
                    "mode": mode, "keyword": keyword,
                    "total": len(day_msgs), "extracted": len(filtered),
                    "messages": filtered,
                }

            # AI 语义匹配
            msg_lines = []
            for i, m in enumerate(day_msgs):
                sender = m.get("sender", "")
                content = m.get("content", "")
                msg_lines.append(f"[{i}] {sender}: {content}")

            kw_prompt = f"""你是一位语义理解专家。用户想搜索与「{keyword}」**意思相近或相关**的聊天消息。

## 语义匹配原则
不要只看消息中是否包含「{keyword}」这个关键词，而是要理解消息的**实际含义**是否和「{keyword}**相关：
1. **同义表达**
2. **相关话题**
3. **隐含关联**
4. **情感/态度相关**
5. **代词指代**

## 注意
- 宁可多选不要漏选，但也不要选明显无关的闲聊
- 如果没有任何相关消息，返回空数组 []
- 不要选太多，通常控制在 5-20 条
- 只返回JSON数组格式的消息编号，如 [0, 3, 7]，不要返回其他内容

以下是 {date_str} 与 {contact_name} 的全部聊天记录（共{len(day_msgs)}条）：

{_chr10().join(msg_lines)}"""

            try:
                req_data = _json.dumps({
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是一位语义理解专家...只返回JSON格式消息编号数组。"},
                        {"role": "user", "content": kw_prompt},
                    ],
                    "temperature": 0.2, "max_tokens": 500,
                }).encode("utf-8")
                req = _req.Request(base_url, data=req_data, headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                })
                with _req.urlopen(req, timeout=30) as resp:
                    result = _json.loads(resp.read().decode("utf-8"))
                ai_text = result["choices"][0]["message"]["content"].strip()
                if ai_text.startswith("```"):
                    ai_text = ai_text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
                indices = _json.loads(ai_text)
                valid_indices = [i for i in indices if isinstance(i, int) and 0 <= i < len(day_msgs)]
                filtered = [day_msgs[i] for i in valid_indices]
                return {
                    "date": date_str, "contact": contact_name,
                    "mode": mode, "keyword": keyword,
                    "total": len(day_msgs), "extracted": len(filtered),
                    "messages": filtered,
                }
            except Exception as e:
                kw_lower = keyword.lower()
                filtered = [m for m in day_msgs if any(k in str(m.get("content","")).lower() for k in kw_lower.split())]
                return {
                    "date": date_str, "contact": contact_name,
                    "mode": mode, "keyword": keyword,
                    "total": len(day_msgs), "extracted": len(filtered),
                    "messages": filtered, "fallback": True,
                    "error": f"AI 语义匹配失败，已退回字面匹配: {e}",
                }

        # 3. AI 筛选模式
        config = get_config()
        from core.app_helpers import get_active_model_config
        api_key, model, base_url = get_active_model_config(config, "chat")

        if not api_key:
            return {"error": "未配置 API Key，无法使用 AI 筛选", "messages": []}

        msg_lines = []
        for i, m in enumerate(day_msgs):
            role = "我" if m.get("role") == "self" else (m.get("sender") or "对方")
            ts = m.get("timestamp", "")[:16].replace("T", " ")
            msg_lines.append(f"[{i}] {ts} {role}: {m.get('content', '')}")

        prompt = f"""你是一位经验丰富的人际沟通分析专家。从以下完整对话中筛选出真正重要的消息。

## 分析方法
1. 先理解整体语境（话题、关系、情绪基调）
2. 感受对话节奏（哪里转变了、哪里信息密度变高）
3. 捕捉隐藏信号（简短回复、语气变化、反复追问等）
4. 关注心理状态（试探、期待、言外之意）
5. 重视动作性信息（时间地点承诺、请求帮忙）

## 注意
- 不要只选带"重要"关键词的消息
- 不要选太多，通常 5-15 条
- 可返回 []

请返回重要消息编号列表 JSON 数组如 [0, 3, 7]。

{_chr10().join(msg_lines)}"""

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "你是人际沟通分析专家。只返回JSON编号数组。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3, "max_tokens": 500,
        }

        try:
            req = _req.Request(
                base_url, data=_json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
                method="POST",
            )
            with _req.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode("utf-8"))
            ai_reply = data["choices"][0]["message"]["content"].strip()
            ai_reply = ai_reply.strip().strip("```json").strip("```").strip()
            indices = _json.loads(ai_reply)
            valid_indices = [int(i) for i in indices if isinstance(i, (int, float)) and 0 <= int(i) < len(day_msgs)]
            filtered = [day_msgs[i] for i in valid_indices]

            return {
                "date": date_str, "contact": contact_name,
                "mode": "ai", "keyword": "",
                "total": len(day_msgs), "extracted": len(filtered),
                "messages": filtered,
            }
        except _err.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")[:300]
            return {"error": f"AI 接口错误 {e.code}: {err_body}", "messages": []}
        except Exception as e:
            return {"error": f"AI 筛选失败: {e}", "messages": []}

    # ==================== 存储统计 API ====================

    @app.get("/api/storage")
    async def get_storage_info():
        project_root = Path(__file__).parent.parent
        data_dir = project_root / "data"
        logs_dir = project_root / "logs"
        config_dir = project_root / "config"

        def get_dir_size(p):
            total = 0
            if p.is_file(): return p.stat().st_size
            if p.is_dir():
                for item in p.rglob("*"):
                    if item.is_file(): total += item.stat().st_size
            return total

        def fmt(b): return round(b / (1024 * 1024), 2)

        data_size = get_dir_size(data_dir)
        logs_size = get_dir_size(logs_dir)
        config_size = get_dir_size(config_dir)

        mem_stats = get_memory_stats()

        return {
            "data_mb": fmt(data_size), "logs_mb": fmt(logs_size),
            "config_mb": fmt(config_size),
            "total_mb": fmt(data_size + logs_size + config_size),
            "memory_messages": mem_stats.get("total_messages", 0),
            "memory_contacts": mem_stats.get("total_contacts", 0),
        }

    # ==================== 运营报告 API ====================

    @app.get("/api/stats/report")
    async def get_operations_report(date: str = "", start_date: str = "", end_date: str = ""):
        # 聊天记忆关闭时，不进行任何统计计算，直接返回零值
        cfg = get_config()
        if not cfg.get("enable_memory", True):
            return {
                "message_overview": {
                    "received_private": 0, "received_group": 0, "received_total": 0,
                    "replied_private": 0, "replied_group": 0, "replied_total": 0,
                    "reply_rate_pct": 0, "unreplied_count": 0,
                    "contact_count": 0, "group_count": 0,
                },
                "daily_trend": [], "hourly_distribution": [],
                "customer_top10": [], "common_questions_top10": [],
                "new_contacts_today": 0, "sleeping_contacts": [],
                "peak_hour": "--",
            }

        target_date = (date or "")[:10]
        filter_start = (start_date or "")[:10]
        filter_end = (end_date or "")[:10]
        # 统计起始日期（用户可重置，重置后只统计该日期之后的数据）
        stats_start_date = cfg.get("stats_start_date", "") or ""

        def _date_ok(ts):
            if not ts: return False
            ts_date = ts[:10]
            # 单日过滤（向后兼容）
            if target_date and not ts_date.startswith(target_date):
                return False
            # 日期范围过滤
            if filter_start and ts_date < filter_start:
                return False
            if filter_end and ts_date > filter_end:
                return False
            # 统计起始日期下限
            if stats_start_date and ts_date < stats_start_date:
                return False
            return True

        mem_stats = get_memory_stats()
        group_stats = get_group_memory_stats()

        # 私聊统计
        all_contacts = list(_MEMORY.keys())
        total_other_private = 0; total_self_private = 0
        replied_count = 0; unreplied_count = 0
        contact_msg_counts = {}

        for cn, messages in _MEMORY.items():
            filtered = [m for m in messages if _date_ok(m.get("timestamp", ""))]
            other = [m for m in filtered if m.get("role") == "other"]
            self_m = [m for m in filtered if m.get("role") == "self"]
            total_other_private += len(other); total_self_private += len(self_m)
            replied_count += sum(1 for m in other if m.get("replied"))
            unreplied_count += sum(1 for m in other if not m.get("replied"))
            if other: contact_msg_counts[cn] = len(other)

        # 群聊统计
        all_groups = list(_GROUP_MEMORY.keys())
        total_other_group = 0; total_self_group = 0
        for gn, messages in _GROUP_MEMORY.items():
            filtered = [m for m in messages if _date_ok(m.get("timestamp", ""))]
            total_other_group += sum(1 for m in filtered if m.get("role") == "other")
            total_self_group += sum(1 for m in filtered if m.get("role") == "self")

        total_received = total_other_private + total_other_group
        total_replied_self = total_self_private + total_self_group
        # 回复率 = 被回复的对方消息数 / 收到的对方消息总数（不是 self 消息数，否则 2 人回复就变成 200%）
        reply_rate = round(replied_count / max(total_received, 1) * 100, 1)

        message_overview = {
            "received_private": total_other_private, "received_group": total_other_group,
            "received_total": total_received,
            "replied_private": total_self_private, "replied_group": total_self_group,
            "replied_total": total_replied_self, "reply_rate_pct": reply_rate,
            "unreplied_count": unreplied_count,
            "contact_count": len(all_contacts), "group_count": len(all_groups),
        }

        # 客户 TOP10
        sorted_contacts = sorted(contact_msg_counts.items(), key=lambda x: x[1], reverse=True)[:10]
        customer_top10 = []
        for name, count in sorted_contacts:
            msgs = list(_MEMORY.get(name, []))
            msgs = [m for m in msgs if _date_ok(m.get("timestamp", ""))]
            self_cnt = sum(1 for m in msgs if m.get("role") == "self")
            first_ts = ""; last_ts = ""
            timestamps = sorted([m.get("timestamp", "") for m in msgs if m.get("timestamp")])
            if timestamps: first_ts = timestamps[0]; last_ts = timestamps[-1]
            customer_top10.append({"name": name, "message_count": count,
                "reply_count": self_cnt, "first_message_time": first_ts, "last_message_time": last_ts})

        # 时段分布
        hour_counter = Counter()
        for cn, messages in _MEMORY.items():
            for msg in messages:
                ts = msg.get("timestamp", "")
                if not _date_ok(ts): continue
                try:
                    if " " in ts and ":" in ts: hp = ts.split(" ")[1].split(":")[0]
                    elif "T" in ts and ":" in ts: hp = ts.split("T")[1].split(":")[0]
                    else: continue
                    h = int(hp)
                    if 0 <= h <= 23: hour_counter[h] += 1
                except (ValueError, IndexError): continue

        hourly_distribution = [{"hour": f"{h:02d}:00", "count": hour_counter.get(h, 0)} for h in range(24)]
        peak_hour = max(hourly_distribution, key=lambda x: x["count"])["hour"] if hourly_distribution else "--"

        # 常见问题 TOP10
        other_content = []
        for cn, messages in _MEMORY.items():
            for msg in messages:
                if msg.get("role") != "other": continue
                if not _date_ok(msg.get("timestamp", "")): continue
                content = str(msg.get("content", "")).strip()
                if 2 <= len(content) <= 200: other_content.append(content)

        content_counter = Counter(other_content)
        cq_top10 = []
        for content, count in content_counter.most_common(10):
            askers = set()
            for cn, messages in _MEMORY.items():
                for m in messages:
                    if m.get("role") != "other": continue
                    if not _date_ok(m.get("timestamp", "")): continue
                    if str(m.get("content", "")).strip() == content: askers.add(cn)
            cq_top10.append({"question": content[:80] + ("..." if len(content) > 80 else ""),
                "frequency": count, "asker_count": len(askers), "sample_askers": list(askers)[:5]})

        # 异常记录
        errors = []; warnings_list = []
        for entry in G.log_buffer:
            level = entry.get("level", "")
            if not _date_ok(entry.get("time", "")): continue
            if level == "ERROR": errors.append(entry)
            elif level == "WARNING": warnings_list.append(entry)

        anomalies = {
            "error_count": len(errors), "warning_count": len(warnings_list),
            "recent_errors": [{"time": e.get("time", ""), "content": str(e.get("msg", ""))[:120]} for e in errors[-20:]],
            "recent_warnings": [{"time": w.get("time", ""), "content": str(w.get("msg", ""))[:120]} for w in warnings_list[-30:]],
        }

        # 新增互动客户（在选定日期范围内首次互动的联系人）
        ref_start = filter_start or stats_start_date or ""
        ref_end = filter_end or ""
        new_today = 0
        for cn, messages in _MEMORY.items():
            ts_list = [m.get("timestamp", "") for m in messages if m.get("timestamp")]
            if ts_list:
                ts_list.sort()
                first_date = ts_list[0][:10]
                in_range = True
                if ref_start and first_date < ref_start:
                    in_range = False
                if ref_end and first_date > ref_end:
                    in_range = False
                if not in_range:
                    continue
                # 如果没有范围限制，也不在 target_date 内，则只统计今天的新增
                if not ref_start and not ref_end and not target_date:
                    if first_date != datetime.now().strftime("%Y-%m-%d"):
                        continue
                new_today += 1

        # 沉睡客户（7天无互动）
        cutoff = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        sleeping = []
        for cn, messages in _MEMORY.items():
            ts = sorted([m.get("timestamp", "") for m in messages if m.get("timestamp")])
            if ts and ts[-1][:10] < cutoff:
                sleeping.append({"name": cn, "last_active": ts[-1][:10], "total_messages": len(messages)})
        sleeping.sort(key=lambda x: x["last_active"])
        sleeping = sleeping[:20]

        # 关键词命中
        sales_kw = ["价格","多少钱","贵不贵","便宜","买","下单","付款","发货","快递",
                     "运费","优惠","折扣","质量","效果","怎么样","好用吗","推荐",
                     "有货吗","库存","现货","预定","定金","全款","分期","退换","售后",
                     "保修","换货","退款","能不能","可以吗","还有吗","怎么卖","什么价",
                     "最低","包邮"]
        kw_hits = Counter(); kw_samples = {}
        for cn, messages in _MEMORY.items():
            for msg in messages:
                if msg.get("role") != "other": continue
                if not _date_ok(msg.get("timestamp", "")): continue
                c = str(msg.get("content", ""))
                for kw in sales_kw:
                    if kw in c:
                        kw_hits[kw] += 1
                        if kw not in kw_samples: kw_samples[kw] = []
                        if len(kw_samples[kw]) < 2: kw_samples[kw].append(c[:60])

        kw_stats = [{"keyword": k, "count": c, "samples": kw_samples.get(k, [])} for k, c in kw_hits.most_common(15)]

        # 产品提及
        product_mentions = []
        try:
            cfg = get_config()
            prods = cfg.get("products", []) or []
            if prods:
                pc = Counter()
                for cn, messages in _MEMORY.items():
                    for msg in messages:
                        if msg.get("role") != "other": continue
                        if not _date_ok(msg.get("timestamp", "")): continue
                        ct = str(msg.get("content", ""))
                        for pr in prods:
                            pn = pr.get("name", "")
                            if pn and pn in ct: pc[pn] += 1
                for pn, cnt in pc.most_common(10):
                    product_mentions.append({"product_name": pn, "mention_count": cnt})
        except Exception: pass

        # 每日趋势：根据筛选范围动态生成天数
        daily_trend = []
        trend_start = filter_start or (datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d")
        trend_end = filter_end or datetime.now().strftime("%Y-%m-%d")
        try:
            td_start = datetime.strptime(trend_start, "%Y-%m-%d")
            td_end = datetime.strptime(trend_end, "%Y-%m-%d")
            # 最多显示60天，防止月份/年份跨度太大
            if (td_end - td_start).days > 60:
                td_start = td_end - timedelta(days=60)
            days_count = (td_end - td_start).days + 1
        except ValueError:
            td_start = datetime.now() - timedelta(days=6)
            td_end = datetime.now()
            days_count = 7
        for i in range(days_count):
            d = (td_start + timedelta(days=i)).strftime("%Y-%m-%d")
            dr = ds = 0; dcs = set()
            for cn, messages in _MEMORY.items():
                flt = [m for m in messages if m.get("timestamp", "").startswith(d)]
                o = sum(1 for m in flt if m.get("role") == "other")
                s = sum(1 for m in flt if m.get("role") == "self")
                dr += o; ds += s
                if o > 0: dcs.add(cn)
            daily_trend.append({"date": d, "received": dr, "replied": ds, "contacts": len(dcs)})

        return {
            "report_date": target_date or "全部",
            "message_overview": message_overview,
            "customer_top10": customer_top10,
            "hourly_distribution": hourly_distribution, "peak_hour": peak_hour,
            "common_questions_top10": cq_top10,
            "anomalies": anomalies,
            "new_contacts_today": new_today,
            "sleeping_contacts": sleeping,
            "keyword_stats": kw_stats,
            "product_mentions": product_mentions,
            "daily_trend": daily_trend,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    # ==================== 日志 API ====================

    @app.get("/api/logs")
    async def get_logs(after: str = ""):
        logs = []
        for entry in G.log_buffer:
            if after and entry["time"] <= after: continue
            logs.append(entry)
        return {"logs": logs}

    # ==================== 统计归零 API ====================

    @app.post("/api/stats/reset")
    async def reset_stats():
        """将统计起始日期设为今天，使之前的运营数据归零，今天及之后的新数据正常显示"""
        c = get_config()
        today = datetime.now().strftime("%Y-%m-%d")
        c["stats_start_date"] = today
        from config_manager import save_config
        save_config()
        return {"message": "统计数据已归零", "stats_start_date": today}

    # ==================== 退出 API ====================

    @app.post("/api/quit")
    async def quit_app():
        import core.globals as _G
        _G.is_running = False
        G.monitor.stop()
        try:
            G.rpa_executor.kill_helper()
        except Exception: pass
        # 用 sys.exit 而非 os._exit，确保 atexit 清理（删 pid/port 文件）能执行
        threading.Timer(0.3, lambda: __import__('sys').exit(0)).start()
        return {"message": "程序即将退出"}


def _chr10():
    """返回换行符（避免在 f-string 内写 \n 被转义）"""
    return "\n"
