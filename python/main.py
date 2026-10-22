# -*- coding: utf-8 -*-
"""
Lin渊Claw 智能助手 v1.0.0 - 主入口
安全/路由/初始化逻辑已拆分到 Cython 保护模块：
  core/security.py — 反调试+完整性校验+Hook检测
  api/routes_core.py — 核心路由+配置默认值+授权代理
  core/app_init.py — 配置/组件/日志初始化
  api/auth_middleware.py — API Token 校验中间件
本文件仅保留 PyInstaller 兼容层 + FastAPI 组装 + 启动入口
"""
import sys
import os
import asyncio

# ========== 修复 Windows asyncio ProactorEventLoop 管道泄漏 ==========
# Electron spawn Python 后立即 stdin.end() 关闭管道，
# 默认 ProactorEventLoop 每 2 秒触发一次 ConnectionResetError
if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except AttributeError:
        pass  # Python < 3.8 不支持，忽略

# ========== PyInstaller noconsole 兼容 ==========
if getattr(sys, "frozen", False):
    if not hasattr(sys.stdout, "write"):
        import io
        sys.stdout = io.TextIOWrapper(sys.__stdout__.buffer if hasattr(sys.__stdout__, "buffer") else open(os.devnull, "w"), encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.__stderr__.buffer if hasattr(sys.__stderr__, "buffer") else open(os.devnull, "w"), encoding="utf-8")
    elif sys.stdout is None:
        import io
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()

# ========== 安全保护（Cython .pyd 保护，反编译无法获取）==========
from core.security import init_protection
init_protection()

# ========== 项目路径 ==========
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

# ========== 初始化（配置/日志/组件 — Cython .pyd 保护）==========
from core.app_init import _clean_stale_caches, setup_logging, init_config, init_components
_clean_stale_caches()
logger = setup_logging()
config = init_config()
_rpa_executor = init_components(config, logger)

# ========== FastAPI 应用 ==========
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="Lin渊Claw 智能助手", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],           # 桌面应用允许所有来源
    allow_credentials=True,        # 允许携带凭证
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],           # 允许所有请求头（含自定义 pin header）
)

# ========== API Token 校验中间件（生产环境）==========
from api.auth_middleware import is_public_path, get_token_from_request, verify_token

@app.middleware("http")
async def auth_token_middleware(request: Request, call_next):
    """生产环境下，非白名单 API 需要携带有效 token"""
    path = request.url.path

    # 静态文件和 OPTIONS 预检请求放行
    if path == "/" or path.startswith("/auth_client") or path.startswith("/i18n_strings") or path.startswith("/favicon") or path.startswith("/assets"):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)
    # 静态文件扩展名放行
    if any(path.endswith(ext) for ext in ('.html', '.css', '.js', '.png', '.jpg', '.ico', '.svg', '.woff', '.woff2', '.ttf', '.eot', '.json')):
        return await call_next(request)

    # 非生产环境跳过
    if not getattr(sys, "frozen", False):
        return await call_next(request)

    # API 路径白名单放行
    if path.startswith("/api/") and is_public_path(path):
        return await call_next(request)

    # 非 API 请求放行（静态文件等）
    if not path.startswith("/api/"):
        return await call_next(request)

    # 校验 token
    token = get_token_from_request(request)
    if not token or not verify_token(token):
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})

    return await call_next(request)

# ========== 路由注册 ==========
from api.routes_core import register_core_routes
from api.routes_memory import register_memory_routes
from api.routes_features import register_feature_routes
from api.routes_report import register_report_routes
from api.routes_preview import register_preview_routes
from api.routes_platform import register_platform_routes

register_core_routes(app)
register_memory_routes(app)
register_feature_routes(app)
register_report_routes(app)
register_preview_routes(app)
register_platform_routes(app)

# ========== 前端静态文件挂载（必须最后注册）==========
from api.routes_core import get_frontend_dir
_frontend_dir = get_frontend_dir()
if os.path.isdir(_frontend_dir):
    app.mount("/", StaticFiles(directory=_frontend_dir, html=True), name="frontend")

# ========== 启动入口 ==========
if __name__ == "__main__":
    import uvicorn
    import subprocess
    import threading
    import time
    import atexit
    import socket

    preferred_port = config.get("python_port", 9527)

    def global_exception_handler(exc_type, exc_value, exc_tb):
        logger.critical("未捕获异常: %s: %s", exc_type.__name__, exc_value, exc_info=True)
    sys.excepthook = global_exception_handler

    def _try_bind(p):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", p)); s.close(); return True
        except OSError:
            try: s.close()
            except Exception: pass
            return False

    port = preferred_port
    if not _try_bind(port):
        logger.warning("端口 %d 被占用，尝试清理残留进程...", port)
        try:
            result = subprocess.run(
                f'netstat -ano | findstr :{port} | findstr LISTENING',
                shell=True, capture_output=True, text=True, timeout=5
            )
            for line in result.stdout.strip().split('\n'):
                parts = line.strip().split()
                if parts:
                    pid = int(parts[-1])
                    if pid > 0:
                        subprocess.run(f'taskkill /pid {pid} /T /F', shell=True, capture_output=True, timeout=5)
                        logger.info("已清理残留进程 PID=%d", pid)
            for _ in range(15):
                time.sleep(0.2)
                if _try_bind(port):
                    logger.info("端口 %d 已释放", port); break
            else:
                logger.warning("端口 %d 等待 3 秒后仍被占用", port)
        except Exception:
            pass

        if not _try_bind(port):
            logger.warning("端口 %d 仍被占用，自动寻找可用端口...", port)
            found = False
            for offset in range(1, 11):
                candidate = preferred_port + offset
                if _try_bind(candidate):
                    port = candidate; found = True; logger.info("已切换到端口: %d", port); break
            if not found:
                logger.error("端口 %d-%d 全部被占用", preferred_port, preferred_port + 10)
                os._exit(1)

    logger.info("=" * 50)
    logger.info("Lin渊Claw 智能助手 v1.0.0")
    logger.info("端口: %d", port)
    logger.info("=" * 50)

    _log_dir = os.path.join(os.path.dirname(__file__), "logs")
    os.makedirs(_log_dir, exist_ok=True)
    with open(os.path.join(_log_dir, "server.pid"), "w") as f:
        f.write(str(os.getpid()))
    with open(os.path.join(_log_dir, "server.port"), "w") as f:
        f.write(str(port))

    def _cleanup():
        try:
            _rpa_executor.kill_helper()
        except Exception:
            pass
        for _f in (os.path.join(_log_dir, "server.pid"), os.path.join(_log_dir, "server.port")):
            try:
                if os.path.exists(_f):
                    os.remove(_f)
            except Exception:
                pass
        # 退出时清理缓存
        _clean_stale_caches()

    atexit.register(_cleanup)

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning",
                timeout_keep_alive=120, limit_concurrency=10,
                log_config=None)
