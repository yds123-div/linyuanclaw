# -*- coding: utf-8 -*-
"""
Lin渊Claw - API 路由：记忆管理、联系人身份、黑名单
"""
from fastapi import HTTPException


def register_memory_routes(app):
    """注册所有记忆/身份/黑名单相关路由到 FastAPI app"""
    
    from ai.chat_memory import (
        get_memory_stats, get_all_contacts, get_contact_messages,
        get_contact_messages_by_date, clear_contact_memory, delete_message,
        clear_all_memory, clear_all_group_memory, export_memory,
        get_all_groups, get_group_messages, get_group_messages_by_date,
        clear_group_memory, delete_group_message, get_group_memory_stats,
        export_group_memory,
        get_group_member_count, set_group_member_count,
        get_contact_identity, get_all_identities, save_contact_identity,
        delete_contact_identity,
        get_self_identity, save_self_identity, clear_self_identity,
        should_auto_reply, get_blacklist, add_to_blacklist, remove_from_blacklist,
        save_contact_id, get_contact_id, get_all_contact_ids,
    )
    from core.chat_replier import _try_fetch_contact_id
    from config_manager import get_config
    import core.globals as G
    import threading

    # ==================== 记忆 API ====================

    @app.get("/api/memory/stats")
    async def api_memory_stats():
        return get_memory_stats()

    @app.get("/api/memory/contacts")
    async def api_memory_contacts():
        return {"contacts": get_all_contacts()}

    @app.get("/api/memory/contact/{contact_name}")
    async def api_memory_contact(contact_name: str):
        msgs = get_contact_messages(contact_name)
        has_sender = any(m.get("sender") for m in msgs)
        return {"contact": contact_name, "is_group": has_sender, "messages": msgs}

    @app.delete("/api/memory/contact/{contact_name}")
    async def api_clear_contact_memory(contact_name: str):
        if not clear_contact_memory(contact_name):
            raise HTTPException(404, "联系人记忆不存在")
        return {"message": "联系人记忆已清空", "status": "ok"}

    @app.delete("/api/memory/contact/{contact_name}/{message_index}")
    async def api_delete_memory_message(contact_name: str, message_index: int):
        if not delete_message(contact_name, message_index):
            raise HTTPException(404, "消息不存在")
        return {"message": "消息已删除", "status": "ok"}

    @app.delete("/api/memory/all")
    async def api_clear_all_memory():
        clear_all_memory()
        return {"message": "全部记忆已清空", "status": "ok"}

    @app.delete("/api/memory/groups/all")
    async def api_clear_all_group_memory():
        clear_all_group_memory()
        return {"message": "全部群聊记忆已清空", "status": "ok"}

    @app.get("/api/memory/export")
    async def api_export_memory():
        return export_memory()

    # ==================== 群聊记忆 API ====================

    @app.get("/api/memory/groups")
    async def api_memory_groups():
        return {"groups": get_all_groups()}

    @app.get("/api/memory/group/{group_name}")
    async def api_memory_group(group_name: str):
        msgs = get_group_messages(group_name)
        members = list(set(m.get("sender") for m in msgs if m.get("sender")))
        real_count = get_group_member_count(group_name)
        return {"group": group_name, "is_group": True, "members": members,
                "member_count": real_count, "messages": msgs}

    @app.delete("/api/memory/group/{group_name}")
    async def api_clear_group_memory(group_name: str):
        if not clear_group_memory(group_name):
            raise HTTPException(404, "群聊记忆不存在")
        return {"message": "群聊记忆已清空", "status": "ok"}

    @app.delete("/api/memory/group/{group_name}/{message_index}")
    async def api_delete_group_message(group_name: str, message_index: int):
        if not delete_group_message(group_name, message_index):
            raise HTTPException(404, "消息不存在")
        return {"message": "消息已删除", "status": "ok"}

    @app.get("/api/memory/group/export")
    async def api_export_group_memory():
        return export_group_memory()

    # ==================== 联系人身份 API ====================

    @app.get("/api/identity/{contact_name}")
    async def api_get_identity(contact_name: str):
        identity = get_contact_identity(contact_name)
        wid = get_contact_id(contact_name)
        result = identity or {}
        if wid and "contact_id" not in result:
            result["contact_id"] = wid
        return {"contact": contact_name, "identity": result}

    @app.put("/api/identity/{contact_name}")
    async def api_save_identity(contact_name: str, body: dict):
        identity = save_contact_identity(contact_name, body)
        return {"contact": contact_name, "identity": identity, "status": "ok"}

    @app.delete("/api/identity/{contact_name}")
    async def api_delete_identity(contact_name: str):
        ok = delete_contact_identity(contact_name)
        return {"contact": contact_name, "status": "deleted" if ok else "not_found"}

    @app.get("/api/identity")
    async def api_get_all_identities():
        return {"identities": get_all_identities(), "contact_ids": get_all_contact_ids()}

    # ==================== 主人自我身份 API ====================

    @app.get("/api/self-identity")
    async def api_get_self_identity():
        return {"self_identity": get_self_identity()}

    @app.put("/api/self-identity")
    async def api_save_self_identity(body: dict):
        identity = save_self_identity(body)
        return {"self_identity": identity, "status": "ok"}

    @app.delete("/api/self-identity")
    async def api_clear_self_identity():
        clear_self_identity()
        return {"status": "cleared"}

    # ==================== 获取联系 ID API ====================

    @app.post("/api/fetch-contact-id/{contact_name}")
    async def api_fetch_contact_id(contact_name: str):
        if not G.is_running and not G.processing:
            return {"error": "请先启动自动回复", "contact_id": ""}
        c = get_config()
        result_holder = {}

        def _do():
            _try_fetch_contact_id(c, contact_name)
            result_holder["contact_id"] = get_contact_id(contact_name)

        t = threading.Thread(target=_do, daemon=True)
        t.start()
        t.join(timeout=30)

        wid = result_holder.get("contact_id", "")
        if wid:
            return {"contact_id": wid, "status": "ok"}
        return {"contact_id": "", "status": "failed", "error": "获取联系ID失败"}

    # ==================== 黑名单 API ====================

    @app.get("/api/blacklist")
    async def api_get_blacklist():
        return {"blacklist": get_blacklist()}

    @app.put("/api/blacklist")
    async def api_add_to_blacklist(body: dict):
        name = body.get("name", "").strip()
        if not name:
            return {"ok": False, "error": "联系人名称不能为空"}
        ok = add_to_blacklist(name)
        if ok:
            return {"ok": True, "blacklist": get_blacklist()}
        return {"ok": False, "error": "该联系人已在黑名单中"}

    @app.delete("/api/blacklist")
    async def api_remove_from_blacklist(body: dict):
        name = body.get("name", "").strip()
        if not name:
            return {"ok": False, "error": "联系人名称不能为空"}
        ok = remove_from_blacklist(name)
        if ok:
            return {"ok": True, "blacklist": get_blacklist()}
        return {"ok": False, "error": "该联系人不在黑名单中"}
