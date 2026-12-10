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
import ctypes

# ========== Windows DPI 感知（必须在任何窗口/GDI 调用之前）==========
# 不做声明时，GetWindowRect 返回的是逻辑坐标（被系统按缩放虚拟化），
# 而屏幕截图和 Interception 鼠标注入使用物理像素。200% 缩放下两者错位，
# 会导致截图截到别的窗口、点击落点偏移。
if sys.platform == 'win32':
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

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

from core import trace_store
trace_store.init()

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

# ========== 手机遥控访问控制 ==========
from api import mobile_access
from api.auth_middleware import is_public_path, get_token_from_request, verify_token

mobile_access.init()


def _get_mobile_token(request: Request):
    """从请求头提取手机端令牌（优先 X-Mobile-Token）。"""
    token = request.headers.get("X-Mobile-Token", "")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
    return token.strip()


@app.middleware("http")
async def access_control_middleware(request: Request, call_next):
    """访问控制

    - 本机回环：保持原有行为（开发模式跳过；生产环境校验 API token）
    - 非回环：只允许手机端白名单接口，且必须携带已配对的移动令牌
    """
    path = request.url.path
    method = request.method

    # 静态文件和 OPTIONS 预检请求放行
    if method == "OPTIONS":
        return await call_next(request)
    if path == "/" or path.startswith("/auth_client") or path.startswith("/i18n_strings") or path.startswith("/favicon") or path.startswith("/assets"):
        return await call_next(request)
    # 静态文件扩展名放行
    if any(path.endswith(ext) for ext in ('.html', '.css', '.js', '.png', '.jpg', '.ico', '.svg', '.woff', '.woff2', '.ttf', '.eot', '.json')):
        return await call_next(request)

    # 非 API 请求放行（静态文件等）
    if not path.startswith("/api/"):
        return await call_next(request)

    client_host = request.client.host if request.client else ""
    is_local = mobile_access.is_loopback(client_host)

    # ===== 手机 / 局域网请求 =====
    if not is_local:
        # 双保险：即使端口仍监听在 0.0.0.0，关闭开关后也立即拒绝局域网请求
        if not config.get("lan_access_enabled", False):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        if not mobile_access.is_mobile_allowed(method, path):
            return JSONResponse(status_code=403, content={"detail": "Forbidden"})
        # 配对接口本身不需要令牌，其余白名单接口必须携带已配对令牌
        if not mobile_access.is_mobile_public(method, path):
            device = mobile_access.verify_token(_get_mobile_token(request))
            if not device:
                return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
            request.state.mobile_device = device
        return await call_next(request)

    # ===== 本机请求：保持原有逻辑 =====
    # 非生产环境跳过
    if not getattr(sys, "frozen", False):
        return await call_next(request)

    # API 路径白名单放行
    if is_public_path(path):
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
from api.routes_mobile import register_mobile_routes
from api.routes_trace import register_trace_routes
from api.routes_ext import register_ext_routes

register_core_routes(app)
register_memory_routes(app)
register_feature_routes(app)
register_report_routes(app)
register_preview_routes(app)
register_platform_routes(app)
register_mobile_routes(app)
register_trace_routes(app)
register_ext_routes(app)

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

    lan_enabled = bool(config.get("lan_access_enabled", False))
    mobile_access.set_port(port)
    mobile_access.set_boot_enabled(lan_enabled)

    logger.info("=" * 50)
    logger.info("Lin渊Claw 智能助手 v1.0.0")
    logger.info("端口: %d", port)
    if lan_enabled:
        _pairing = mobile_access.pairing_info(True)
        logger.info("局域网手机访问: 已开启")
        for _url in _pairing["urls"]:
            logger.info("手机访问地址: %s", _url)
        logger.info("手机配对码: %s（%d 秒内有效）", _pairing["code"], _pairing["expires_in"])
    else:
        logger.info("局域网手机访问: 未开启（仅本机可访问）")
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

    bind_host = "0.0.0.0" if lan_enabled else "127.0.0.1"
    uvicorn.run(app, host=bind_host, port=port, log_level="warning",
                timeout_keep_alive=120, limit_concurrency=10,
                log_config=None)
