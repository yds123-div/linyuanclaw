# -*- coding: utf-8 -*-
"""
消息检测层 - HandleCount 变化检测（多微信窗口版 + 消息累积）
目标软件收到消息时进程 HandleCount 会明显变化（通常 +10 以上）

多微信窗口支持：
  - 每个微信 PID 启动独立的监控线程
  - 检测到某个微信有消息时，回调带上 hwnd/pid 来源信息
  - 新窗口出现时自动启动监控，窗口关闭时自动停止
  - 处理某窗口消息时，只暂停该窗口的监控，其他窗口继续监听
  - 其他窗口的信号累积到 _pending_signals 队列，当前窗口处理完后自动消费

阈值设为 8：
  - 日常操作（鼠标移动、界面刷新）波动通常 < 5
  - 收到消息变化通常 10+
  - 兼顾灵敏度和准确度

误触发由 AI [SKIP] 机制过滤
"""
import ctypes
from ctypes import wintypes
import logging
import random
import threading
import time

logger = logging.getLogger("monitor")

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
PROCESS_QUERY_INFORMATION = 0x0400


class _WindowMonitor:
    """单个微信窗口的 HandleCount 监控器（内部类）"""

    def __init__(self, hwnd, pid, poll_interval_ms, handle_threshold, parent):
        self.hwnd = hwnd
        self.pid = pid
        self.poll_interval_ms = poll_interval_ms
        self.handle_threshold = handle_threshold
        self.parent = parent  # MessageMonitor 引用
        self._running = False
        self._paused = False
        self._thread = None
        self._last_hc = 0
        self.total_detected = 0
        self._last_detect_time = 0

    def _get_handle_count(self, pid):
        """获取进程 HandleCount"""
        handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            return None
        count = wintypes.DWORD()
        ok = kernel32.GetProcessHandleCount(handle, ctypes.byref(count))
        kernel32.CloseHandle(handle)
        return count.value if ok else None

    def _try_trigger(self, reason):
        """尝试触发回调（带冷却），附带 hwnd/pid 来源信息"""
        now = time.time()
        if now - self._last_detect_time < random.uniform(0.8, 1.5):
            return
        self._last_detect_time = now
        self.total_detected += 1
        logger.info("检测到消息信号: %s (hwnd=%s, pid=%s, 累计: %d)",
                     reason, self.hwnd, self.pid, self.total_detected)

        # 调试记录
        try:
            from detection.debug_recorder import get_recorder
            rec = get_recorder()
            rec.log("handlecount_trigger", {
                "reason": reason,
                "total_detected": self.total_detected,
                "current_hc": self._last_hc,
                "target_pid": self.pid,
                "target_hwnd": self.hwnd,
            })
        except Exception:
            pass

        if self.parent._callback:
            self.parent._callback(1, self.hwnd, self.pid)

    def _monitor_loop(self):
        """单个窗口的监控线程"""
        self._last_hc = self._get_handle_count(self.pid) or 0
        logger.info("窗口监控启动: hwnd=%s pid=%s hc=%s",
                     self.hwnd, self.pid, self._last_hc)

        heartbeat = 0
        interval = self.poll_interval_ms / 1000.0

        while self._running:
            try:
                if self._paused:
                    time.sleep(interval)
                    continue

                if not user32.IsWindow(self.hwnd):
                    logger.info("窗口 hwnd=%s 已关闭，停止监控", self.hwnd)
                    break

                current_hc = self._get_handle_count(self.pid)
                if current_hc is None:
                    # 进程可能已退出
                    logger.info("PID %s HandleCount 获取失败，可能进程已退出", self.pid)
                    break

                if self._last_hc > 0:
                    diff = current_hc - self._last_hc
                    if diff >= self.handle_threshold:
                        self._last_hc = current_hc
                        self._try_trigger(f"HandleCount +{diff}")

                self._last_hc = current_hc or self._last_hc

                heartbeat += 1
                if heartbeat % 300 == 0:
                    logger.info("窗口监控心跳: hwnd=%s hc=%s 累计=%d",
                                self.hwnd, current_hc, self.total_detected)

            except Exception as e:
                logger.error("窗口监控异常 (hwnd=%s): %s", self.hwnd, e)

            time.sleep(random.uniform(interval * 0.7, interval))

        logger.info("窗口监控退出: hwnd=%s pid=%s", self.hwnd, self.pid)

    def start(self):
        """启动监控线程"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """停止监控线程"""
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None

    def pause(self):
        self._paused = True
        logger.info("窗口监控暂停: hwnd=%s", self.hwnd)

    def resume(self):
        """恢复监控，重置 HandleCount 基准值"""
        self._last_hc = self._get_handle_count(self.pid) or 0
        self._paused = False
        self._last_detect_time = time.time() + 0.3
        logger.info("窗口监控恢复: hwnd=%s (hc基准=%s)", self.hwnd, self._last_hc)


class MessageMonitor:
    """
    多微信窗口消息监控器 + 消息累积机制

    核心逻辑：
      - 每个微信窗口独立线程监控 HandleCount 变化
      - 处理某窗口消息时，只暂停该窗口的监控（其他窗口继续监听）
      - 其他窗口的消息信号累积到 _pending_signals 队列
      - 当前窗口处理完后，自动消费累积队列（按先进先出处理）
      - 同一时间只有一个 process_message 在执行（通过 G.processing 锁保证）
    """

    def __init__(self, poll_interval_ms=1000, handle_threshold=8,
                 detection_method="handlecount", unread_poll_interval_ms=10000):
        self.poll_interval_ms = poll_interval_ms
        self.handle_threshold = handle_threshold
        self.detection_method = detection_method or "handlecount"
        self.unread_poll_interval_ms = int(unread_poll_interval_ms or 10000)
        self._unread_poller = None
        self._running = False
        self._paused = False
        self._callback = None
        self._monitors = {}  # {(hwnd, pid): _WindowMonitor}
        self._monitors_lock = threading.Lock()
        self._scanner_thread = None
        self.total_detected = 0
        self._last_detect_time = 0
        self._target_hwnd = 0  # 兼容：单窗口模式下的主窗口
        self._target_pid = 0
        # 兼容旧代码的 _pending_lock 和 _pending_messages
        self._pending_lock = threading.Lock()
        self._pending_messages = []

        # ★ 多窗口消息累积机制
        self._pending_signals = []  # [(hwnd, pid), ...] 累积的其他窗口信号
        self._pending_signals_lock = threading.Lock()
        self._processing_hwnd = 0  # 当前正在处理消息的窗口 hwnd（0=无）

    def _find_all_wechat_windows(self):
        """查找所有微信主窗口（按 PID 分组选主窗口）"""
        import core.globals as G
        if G.window_helper:
            return G.window_helper.find_all_im_windows()
        # 回退：G.window_helper 未初始化时自己创建
        from utils.window_helper import WindowHelper
        wh = WindowHelper()
        return wh.find_all_im_windows()

    def _sync_monitors(self):
        """扫描微信窗口，为新增窗口启动监控，移除已关闭窗口的监控"""
        try:
            windows = self._find_all_wechat_windows()
        except Exception as e:
            logger.error("扫描微信窗口失败: %s", e)
            return

        active_keys = set()
        for w in windows:
            hwnd = w["hwnd"]
            pid = w["pid"]
            key = (hwnd, pid)
            active_keys.add(key)

            with self._monitors_lock:
                if key not in self._monitors:
                    # 新窗口，启动监控
                    mon = _WindowMonitor(hwnd, pid, self.poll_interval_ms,
                                         self.handle_threshold, self)
                    self._monitors[key] = mon
                    if not self._paused:
                        mon.start()
                    logger.info("新增微信窗口监控: hwnd=%s pid=%s", hwnd, pid)

        # 停止已关闭的窗口监控
        with self._monitors_lock:
            dead_keys = [k for k in self._monitors if k not in active_keys]
            for key in dead_keys:
                mon = self._monitors.pop(key)
                mon.stop()
                logger.info("移除已关闭窗口监控: hwnd=%s pid=%s", key[0], key[1])

        # 更新兼容字段
        if windows:
            self._target_hwnd = windows[0]["hwnd"]
            self._target_pid = windows[0]["pid"]

    def _scanner_loop(self):
        """定期扫描微信窗口列表，动态增减监控线程"""
        logger.info("多窗口扫描器已启动")
        while self._running:
            try:
                if not self._paused:
                    self._sync_monitors()
            except Exception as e:
                logger.error("窗口扫描异常: %s", e)
            time.sleep(5)  # 每 5 秒扫描一次窗口列表

    # ====== 公开接口 ======

    def set_detection_method(self, method, unread_poll_interval_ms=None):
        """切换检测方式：handlecount / unread_poll。"""
        method = method or "handlecount"
        self.detection_method = method
        if unread_poll_interval_ms:
            self.unread_poll_interval_ms = int(unread_poll_interval_ms)
        if self._unread_poller:
            self._unread_poller.interval_ms = max(1000, int(self.unread_poll_interval_ms))
        logger.info("消息检测方式: %s (未读轮询间隔 %dms)",
                    self.detection_method, self.unread_poll_interval_ms)

    def start(self, callback):
        """启动监控"""
        if self._running:
            return
        self._callback = callback
        self._running = True
        self._paused = False

        if self.detection_method == "unread_poll":
            from detection.unread_poller import UnreadPoller
            self._unread_poller = UnreadPoller(
                interval_ms=self.unread_poll_interval_ms,
                callback=callback,
            )
            self._unread_poller.start()
            logger.info("未读角标轮询监控已启动 (间隔 %dms)",
                        self.unread_poll_interval_ms)
            return

        # 首次扫描+启动所有窗口监控
        self._sync_monitors()

        # 启动窗口扫描线程（定期发现新窗口/清理已关闭窗口）
        self._scanner_thread = threading.Thread(target=self._scanner_loop, daemon=True)
        self._scanner_thread.start()

        logger.info("多窗口消息监控已启动 (间隔 %dms, 阈值 %d, 监控 %d 个窗口)",
                     self.poll_interval_ms, self.handle_threshold, len(self._monitors))

    def stop(self):
        """停止所有监控"""
        self._running = False
        if self._unread_poller:
            self._unread_poller.stop()
            self._unread_poller = None
        with self._monitors_lock:
            for mon in self._monitors.values():
                mon.stop()
            self._monitors.clear()
        if self._scanner_thread:
            self._scanner_thread.join(timeout=5)
        self._scanner_thread = None
        # 清空累积队列
        with self._pending_signals_lock:
            self._pending_signals.clear()
            self._processing_hwnd = 0
        logger.info("多窗口消息监控已停止")

    def is_running(self):
        return self._running

    def get_last_scan(self):
        if self._unread_poller is not None:
            return self._unread_poller.get_last_scan()
        return {}

    def is_paused(self):
        if self._unread_poller is not None:
            return self._unread_poller.is_paused()
        return self._paused

    def pause(self, hwnd=None):
        """暂停监控（多窗口模式下只暂停指定窗口，其他窗口继续监听）

        Args:
            hwnd: 要暂停的窗口句柄。为 None 或 0 时暂停所有（兼容旧行为）
        """
        if self._unread_poller is not None:
            self._paused = True
            self._unread_poller.pause()
            return

        if not hwnd:
            # 兼容旧代码：无 hwnd 参数时暂停所有
            self._paused = True
            with self._monitors_lock:
                for mon in self._monitors.values():
                    mon.pause()
            logger.info("多窗口消息监控已全部暂停")
            return

        # ★ 只暂停指定窗口的监控
        self._processing_hwnd = hwnd
        with self._monitors_lock:
            for key, mon in self._monitors.items():
                if key[0] == hwnd:
                    mon.pause()
                    logger.info("只暂停窗口 hwnd=%s 的监控（其他窗口继续监听）", hwnd)
                    break
        # 注意：不设 self._paused = True，让其他窗口和扫描器继续运行

    def resume(self, hwnd=None):
        """恢复监控（多窗口模式下只恢复指定窗口）

        Args:
            hwnd: 要恢复的窗口句柄。为 None 或 0 时恢复所有（兼容旧行为）
        """
        if self._unread_poller is not None:
            self._paused = False
            self._unread_poller.resume()
            return

        if not hwnd:
            # 兼容旧代码：无 hwnd 参数时恢复所有
            self._paused = False
            self._processing_hwnd = 0
            with self._monitors_lock:
                for mon in self._monitors.values():
                    mon.resume()
            self._last_detect_time = time.time() + 0.3
            logger.info("多窗口消息监控已全部恢复")
            return

        # ★ 只恢复指定窗口的监控
        self._processing_hwnd = 0
        with self._monitors_lock:
            for key, mon in self._monitors.items():
                if key[0] == hwnd:
                    mon.resume()
                    logger.info("恢复窗口 hwnd=%s 的监控", hwnd)
                    break

    def add_pending_signal(self, hwnd, pid):
        """将其他窗口的消息信号累积到待处理队列

        当正在处理某个窗口的消息时，其他窗口的信号不丢弃，
        而是存入 _pending_signals 队列，等当前窗口处理完后消费。
        同一窗口的多次信号只保留一条（去重）。
        """
        with self._pending_signals_lock:
            # 去重：同一窗口只保留一条
            for existing in self._pending_signals:
                if existing[0] == hwnd:
                    logger.debug("窗口 hwnd=%s 已在累积队列中，跳过重复", hwnd)
                    return
            self._pending_signals.append((hwnd, pid))
            logger.info("累积窗口 hwnd=%s pid=%s 的消息信号（队列长度: %d）",
                        hwnd, pid, len(self._pending_signals))

    def pop_pending_signal(self):
        """取出下一条待处理的累积信号（先进先出）

        Returns:
            (hwnd, pid) 或 None（队列为空时）
        """
        with self._pending_signals_lock:
            if self._pending_signals:
                signal = self._pending_signals.pop(0)
                logger.info("消费累积信号: hwnd=%s pid=%s（剩余: %d）",
                            signal[0], signal[1], len(self._pending_signals))
                return signal
            return None

    def has_pending_signals(self):
        """是否有累积的待处理信号"""
        with self._pending_signals_lock:
            return len(self._pending_signals) > 0

    def get_pending_count(self):
        """获取累积信号数量"""
        with self._pending_signals_lock:
            return len(self._pending_signals)

    def reset(self):
        """重置所有计数"""
        self.total_detected = 0
        if self._unread_poller is not None:
            self._unread_poller.reset()
            return
        with self._monitors_lock:
            for mon in self._monitors.values():
                mon.total_detected = 0
                mon._last_hc = mon._get_handle_count(mon.pid) or 0
        # 重新扫描窗口
        if self._running:
            self._sync_monitors()
