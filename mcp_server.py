# -*- coding: utf-8 -*-
"""从仓库根启动 Lin渊Claw MCP server（stdio）。

用于 Claude Code 等客户端；不依赖启动时的工作目录：
    claude mcp add linyuanclaw -- <venv-python> <repo>/mcp_server.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from linyuanclaw_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()