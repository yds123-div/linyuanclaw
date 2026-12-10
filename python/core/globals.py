# -*- coding: utf-8 -*-
"""
Lin渊Claw - 全局共享状态
所有核心子模块通过此模块共享运行时状态（避免循环导入）
"""
import threading
from collections import deque

# ====== 运行时标志 ======
is_running = False
processing = False
processing_lock = threading.Lock()
# 手机端人工代发进行中：即使自动回复已暂停，也允许打字管道工作
manual_send_active = False

# ====== 多微信窗口支持 ======
# 当前正在处理的微信窗口句柄（0 表示未指定，使用默认行为）
active_hwnd = 0
# 当前打开的未读会话行指纹（网页平台冷却用）
current_unread_key = ""
current_unread_contact = ""
# 当前打开的未读会话行中心 y（网页平台脱钩时排除）
current_unread_row_y = 0
# 当前打开的未读会话“身份指纹”（头像+昵称，用于回复上限冷却）
current_unread_identity = ""
# 最近一次 read-current 的识别结果（MCP 外部编排用于 OCR 失败时回退）
last_read_contact = ""
last_read_hwnd = 0
last_read_at = 0.0
# 启用回复的窗口句柄集合（空=全部窗口都回复，非空=只回复集合中的窗口）
enabled_hwnds = set()

# ====== 日志缓冲区 ======
log_buffer = deque(maxlen=500)

# ====== 组件实例（启动时初始化） ======
window_helper = None
monitor = None
red_dot_detector = None
rate_limiter = None
rpa_executor = None
spam_tracker = None
logger = None


def init_components(wh, mon, rdd, rl, rpa, st, lg):
    """一次性注入组件实例（main.py 启动时调用）"""
    global window_helper, monitor, red_dot_detector
    global rate_limiter, rpa_executor, spam_tracker, logger
    window_helper = wh
    monitor = mon
    red_dot_detector = rdd
    rate_limiter = rl
    rpa_executor = rpa
    spam_tracker = st
    logger = lg
