# -*- coding: utf-8 -*-
"""Lin渊Claw MCP server（stdio，mcp 2.x MCPServer）。"""

from __future__ import annotations

from mcp.server import MCPServer

from . import __version__
from .backend import Backend
from .tools import register_all

INSTRUCTIONS = """\
Lin渊Claw 是同机运行的 Windows 聊天自动回复工具。这个 MCP server 把它的能力暴露给 AI 客户端。

推荐闭环（外部编排）：
1. lc_start_session(stop_auto_reply=true) 领取租约，并停掉自动回复循环
2. lc_scan_unread() 看有没有未读
3. lc_open_next_unread() 打开下一个未读会话
4. lc_read_current_chat() 拿到联系人名和消息
5. lc_build_context(contact) 读取记忆/状态/节奏/知识库
6. 由客户端生成回复（可用 mentor_skill prompt 或 lc_get_mentor_skill 加载军师规则）
7. lc_review_reply(reply, contact) 发送前评审；passed=false 就改写
8. lc_send_reply(reply, contact, request_id=稳定ID) 真实发送
9. lc_disengage() 脱钩，回到第 2 步处理下一个
10. lc_end_session() 结束租约

注意：
- 后端必须已启动；否则工具返回 backend_unavailable。
- 租约默认 120 秒，长流程用 lc_heartbeat_session 续期。
- 危险操作（quit/删记忆/改配置）默认不注册；需要 LINYUANCLAW_MCP_ADMIN=1。
- 话术库（外部付费服务）默认不调用。
"""

mcp = MCPServer(
    name="linyuanclaw",
    title="Lin渊Claw",
    version=__version__,
    instructions=INSTRUCTIONS,
)

_backend = Backend()
register_all(mcp, _backend)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()