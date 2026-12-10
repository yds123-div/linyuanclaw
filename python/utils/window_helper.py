# -*- coding: utf-8 -*-
"""
窗口操作工具
- 查找目标窗口句柄
- 激活窗口到前台
- 获取窗口位置信息
- 固定比例划分各功能区域
"""
import ctypes
import logging
import random
import re
import time
from ctypes import c_long, wintypes


logger = logging.getLogger("window")

# 目标窗口类名（按优先级排序）
TARGET_WINDOW_CLASSES = [
    "Qt51514QWindowIcon",
    "Qt5152QWindowIcon",
    "Qt51515QWindowIcon",
    "Qt51516QWindowIcon",
    "WeChatMainWndForPC",
]

# Windows 常量
SW_RESTORE = 9
SW_SHOW = 5
SW_SHOWMINIMIZED = 2
SW_SHOWMAXIMIZED = 3
SW_SHOWNORMAL = 1


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", c_long),
        ("top", c_long),
        ("right", c_long),
        ("bottom", c_long),
    ]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint),
        ("flags", ctypes.c_uint),
        ("showCmd", ctypes.c_uint),
        ("ptMinPosition", c_long * 2),
        ("ptMaxPosition", c_long * 2),
        ("rcNormalPosition", RECT),
    ]



class WindowHelper:
    """Windows 窗口操作封装 -- 固定比例区域划分（多微信窗口支持）"""

    # 基准窗口尺寸（100% 缩放下微信默认窗口大小）
    _BASE_WIN_W = 761
    _BASE_WIN_H = 616
    # 标准缩放档位（覆盖到 4K/8K 屔幕的 350% 缩放）
    _STANDARD_SCALES = [1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.5]

    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32
        self._hwnd_main = None
        self._hwnd_render = None
        # ====== 多微信窗口支持 ======
        # 当前激活的微信窗口句柄（由 MessageMonitor 回调设置）
        # 非 0 时，find_im_window() 优先返回此句柄
        self._active_hwnd = 0
        # ====== DPI 缩放 ======
        # "auto" = 自动检测，其他值如 1.0/1.25/1.5/1.75/2.0 = 手动指定
        self._dpi_scale_mode = "auto"
        self._dpi_scale_cache = None  # 缓存自动检测的结果
        self._dpi_scale_hwnd = None   # 缓存对应的窗口句柄（窗口切换时重新检测）
        # ====== 自定义窗口区域（可视化框选）======
        # 非空时优先使用用户框选的区域，覆盖默认锚点计算
        self._custom_regions = None  # dict or None
        # 框选时的窗口尺寸；运行中按“当前尺寸 / 框选时尺寸”缩放
        self._custom_base_size = None  # {"w": int, "h": int} or None
        # ====== 自定义目标窗口标识（可视化框选时锁定）======
        # 非空时 find_im_window() 用这个类名/标题查找，不再写死微信
        self._custom_window_class = None   # 窗口类名，如 "Qt51514QWindowIcon"
        self._custom_window_title = None   # 窗口标题，如 "微信"

    # ====== 窗口基础操作 ======

    def _get_window_text(self, hwnd):
        length = self.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(256, length + 1))
        self.user32.GetWindowTextW(hwnd, buf, len(buf))
        return buf.value.strip()

    def _get_class_name(self, hwnd):
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value.strip()

    def _get_window_placement(self, hwnd):
        placement = WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(WINDOWPLACEMENT)
        if self.user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
            return placement
        return None

    def _collect_target_windows(self):
        candidates = []

        # 确定要匹配的窗口类名和标题列表
        if self._custom_window_class or self._custom_window_title:
            # 自定义模式：用用户锁定的窗口标识
            match_classes = [self._custom_window_class] if self._custom_window_class else []
            match_titles = [self._custom_window_title] if self._custom_window_title else []
            logger.debug("自定义窗口搜索: classes=%s, titles=%s", match_classes, match_titles)
        else:
            # 默认模式：用微信窗口类名和标题
            match_classes = TARGET_WINDOW_CLASSES
            match_titles = ["微信", "Weixin"]

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def enum_windows_proc(hwnd, _):
            if not self.user32.IsWindow(hwnd):
                return True
            class_name = self._get_class_name(hwnd)
            title = self._get_window_text(hwnd)
            # 匹配窗口（按类名或标题）
            matched = False
            if match_classes and class_name in match_classes:
                matched = True
            if match_titles and title in match_titles:
                matched = True
            if not matched:
                return True
            rect = self.get_window_rect(hwnd)
            if rect:
                w, h = rect[2] - rect[0], rect[3] - rect[1]
                # 过滤掉太小的窗口（阴影窗口/边框窗口通常很小）
                # 微信主窗口最小也有 500x400，小于此的几乎不可能是主窗口
                min_w, min_h = 300, 200
                too_small = w < min_w and h < min_h
                has_render_child = self._has_render_child(hwnd)
                placement = self._get_window_placement(hwnd)

                # 获取正常尺寸（最小化时当前尺寸不准，用 WINDOWPLACEMENT）
                normal_w, normal_h = w, h
                if placement:
                    nr = placement.rcNormalPosition
                    normal_w, normal_h = nr.right - nr.left, nr.bottom - nr.top

                candidates.append({
                    "hwnd": hwnd,
                    "class_name": class_name,
                    "title": title,
                    "rect": rect,
                    "width": w,
                    "height": h,
                    "normal_width": normal_w,
                    "normal_height": normal_h,
                    "visible": bool(self.user32.IsWindowVisible(hwnd)),
                    "placement": placement,
                    "too_small": too_small,
                    "has_render_child": has_render_child,
                })
            return True

        self.user32.EnumWindows(enum_windows_proc, 0)
        return candidates

    def _has_render_child(self, hwnd):
        """检查窗口是否有渲染子窗口

        检测以下子窗口类名：
          - Chrome_WidgetWin_0 / Chrome_WidgetWin_1（CEF 渲染窗口）
          - MMUIRender / MMUIRenderSubWindowHW（旧版微信渲染窗口）
          - Chrome_RenderWidgetHostHWND（CEF RenderWidget）
          - Intermediate D3D Window（D3D 渲染窗口）

        有渲染子窗口 = 真正的微信窗口，而不是阴影/边框窗口
        注意：新版微信最小化时主窗口可能没有这些子窗口
        """
        found = [False]

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def enum_cb(child, _):
            buf = ctypes.create_unicode_buffer(256)
            self.user32.GetClassNameW(child, buf, 256)
            cls = buf.value
            if ("Chrome_WidgetWin" in cls
                    or "MMUIRender" in cls
                    or "Chrome_RenderWidgetHostHWND" in cls
                    or "Intermediate D3D" in cls):
                found[0] = True
                return False  # 找到了就停
            return True

        self.user32.EnumChildWindows(hwnd, enum_cb, 0)
        return found[0]

    def _normalize_window_title(self, title):
        """归一化窗口标题：去掉前导未读数、浏览器后缀和零宽字符。"""
        t = (title or "").replace("​", "").strip()
        t = re.sub(r"^\(\d+\)\s*", "", t)
        for suffix in (" - Microsoft Edge", " - Google Chrome", " - Microsoft​ Edge"):
            if t.endswith(suffix):
                t = t[: -len(suffix)].strip()
        return t.lower()

    def _title_core(self, title):
        """取标题里稳定的部分，忽略“和另外 N 个页面”和“ - 个人”等会变化的后缀。"""
        t = self._normalize_window_title(title)
        for sep in (" 和另外", " - "):
            if sep in t:
                t = t.split(sep, 1)[0]
        return t.strip()

    def _score_window(self, candidate, fg_hwnd):
        score = 0

        # ★ 最强信号：有渲染子窗口（+150）
        # 阴影/边框窗口不会有这些子窗口
        # 注意：新版微信最小化时主窗口没有渲染子窗口，所以权重不能太高
        if candidate.get("has_render_child"):
            score += 150

        # ★ 次强信号：标题是"微信"（+200）
        # 新版微信主窗口标题固定为"微信"，辅助窗口标题为"Weixin"
        if candidate["title"] == "微信":
            score += 200
        # 标题是"Weixin" → 辅助窗口，大幅扣分
        elif candidate["title"] == "Weixin":
            score -= 200

        # ★ 自定义平台：优先匹配框选时锁定的标题核心/类名
        if self._custom_window_title:
            cur = self._title_core(candidate["title"])
            want = self._title_core(self._custom_window_title)
            if cur and want:
                if cur == want:
                    score += 240
                elif want in cur or cur in want:
                    score += 200
                else:
                    # 自定义标题存在时，明显不相关的 Chromium 窗口（DevTools/QQ 等）降权
                    score -= 100
        if self._custom_window_class and candidate.get("class_name") == self._custom_window_class:
            score += 40

        # ★ 正常尺寸（WINDOWPLACEMENT 中的 rcNormalPosition）
        # 最小化时当前尺寸很小，但正常尺寸仍然大 → 说明是主窗口
        nw = candidate.get("normal_width", 0)
        nh = candidate.get("normal_height", 0)
        if nw >= 500:
            score += 80
        if nh >= 400:
            score += 80
        # 正常尺寸太小 → 辅助窗口
        if nw < 300 and nh < 300:
            score -= 100

        # 当前尺寸（最小化时可能很小，权重低）
        if candidate["width"] >= 500:
            score += 10
        if candidate["height"] >= 400:
            score += 10

        # 太小的窗口大幅扣分（阴影窗口通常只有几十像素）
        if candidate.get("too_small"):
            score -= 100

        # 可见性 & 状态（权重降低，因为最小化的主窗口仍然是正确选择）
        if candidate["visible"]:
            score += 10
        if candidate["hwnd"] == fg_hwnd:
            score += 15
        placement = candidate.get("placement")
        if placement and placement.showCmd in {SW_SHOWNORMAL, SW_SHOWMAXIMIZED}:
            score += 10
        if placement and placement.showCmd == SW_SHOWMINIMIZED:
            score -= 5  # 最小化只轻微扣分，不影响选中

        return score

    def _choose_best_target_window(self, candidates):
        if not candidates:
            return None
        fg_hwnd = self.user32.GetForegroundWindow()
        ranked = sorted(candidates, key=lambda item: self._score_window(item, fg_hwnd), reverse=True)
        best = ranked[0]
        # 日志：输出所有候选窗口的评分，便于排查选错窗口的问题
        for i, c in enumerate(ranked[:5]):
            logger.debug(
                "候选窗口[%d]: hwnd=%s title='%s' class=%s %dx%d score=%d render=%s",
                i, c["hwnd"], c["title"], c["class_name"],
                c["width"], c["height"],
                self._score_window(c, fg_hwnd),
                c.get("has_render_child", "?"),
            )
        logger.info(
            "选中的目标窗口: hwnd=%s title='%s' class=%s %dx%d render=%s",
            best["hwnd"], best["title"], best["class_name"],
            best["width"], best["height"],
            best.get("has_render_child", "?"),
        )
        return best["hwnd"]

    def _is_valid_main_window(self, hwnd):
        """校验缓存的窗口句柄是否仍然有效的主窗口

        缓存验证策略（轻量级，避免高频 EnumChildWindows 调用）：
        1. IsWindow(hwnd) — 窗口是否仍存在（最重要）
        2. 类名/标题快速检查 — 确认没有被复用为其他窗口
        不做 EnumChildWindows 渲染子窗口检查（太重，每2秒调用一次会刷日志+浪费CPU）
        """
        if not hwnd or not self.user32.IsWindow(hwnd):
            return False
        class_name = self._get_class_name(hwnd)
        title = self._get_window_text(hwnd)

        if self._custom_window_class or self._custom_window_title:
            # 自定义模式：按用户锁定的标识校验
            if self._custom_window_class and class_name != self._custom_window_class:
                return False
            if self._custom_window_title and title:
                # 标题里的未读数/页数会变，按核心标题做包含匹配，
                # 与 _score_window 的判定保持一致，避免每秒重选。
                cur = self._title_core(title)
                want = self._title_core(self._custom_window_title)
                if cur and want and want not in cur and cur not in want:
                    return False
        else:
            # 默认模式：微信窗口类名和标题校验
            if class_name not in TARGET_WINDOW_CLASSES and "Qt" not in class_name:
                return False
            if title and title not in ("微信", "Weixin"):
                return False
        return True

    def find_im_window(self):
        """查找目标主窗口句柄，缓存结果（带有效性校验）

        多微信窗口模式：如果设置了 active_hwnd，优先使用它
        """
        # ====== 多微信窗口支持 ======
        # 如果设置了 active_hwnd，优先返回它（只要窗口还有效）
        if self._active_hwnd and self._is_valid_main_window(self._active_hwnd):
            return self._active_hwnd

        if self._hwnd_main and self._is_valid_main_window(self._hwnd_main):
            return self._hwnd_main

        # 缓存失效，重新搜索
        if self._hwnd_main:
            logger.info("缓存的窗口句柄 %s 不再有效，重新搜索", self._hwnd_main)
            self._hwnd_main = None
            self._hwnd_render = None

        hwnd = self._choose_best_target_window(self._collect_target_windows())
        if hwnd:
            self._hwnd_main = hwnd
            self._hwnd_render = None
        return hwnd

    def get_render_hwnd(self):
        """获取目标渲染子窗口句柄

        兼容新版微信：主窗口最小化时可能没有渲染子窗口，返回 None 不影响功能
        （截图和区域计算都基于主窗口 hwnd，不依赖渲染子窗口）
        """
        if self._hwnd_render and self.user32.IsWindow(self._hwnd_render):
            return self._hwnd_render

        hwnd_main = self.find_im_window()
        if not hwnd_main:
            return None

        result = [None]

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def enum_cb(child, _):
            buf = ctypes.create_unicode_buffer(256)
            self.user32.GetClassNameW(child, buf, 256)
            cls = buf.value
            if ("MMUIRender" in cls
                    or "Chrome_WidgetWin" in cls
                    or "Chrome_RenderWidgetHostHWND" in cls):
                result[0] = child
            return True

        self.user32.EnumChildWindows(hwnd_main, enum_cb, 0)
        self._hwnd_render = result[0]
        return self._hwnd_render

    def get_window_rect(self, hwnd=None):
        """获取窗口位置 (left, top, right, bottom)"""
        hwnd = hwnd or self.find_im_window()
        if not hwnd:
            return None
        rect = RECT()
        self.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return (rect.left, rect.top, rect.right, rect.bottom)

    def get_window_size(self, hwnd=None):
        """获取窗口尺寸 (width, height)"""
        r = self.get_window_rect(hwnd)
        if not r:
            return (0, 0)
        return (r[2] - r[0], r[3] - r[1])

    def bring_to_front(self, hwnd=None):
        """安全激活窗口到前台（多策略尝试）"""
        hwnd = hwnd or self.find_im_window()
        if not hwnd or not self.user32.IsWindow(hwnd):
            return False

        try:
            # ★ 先检查窗口是否已经在前台且非最小化，避免重复操作导致闪烁
            fg_hwnd = self.user32.GetForegroundWindow()
            _placement = WINDOWPLACEMENT()
            _placement.length = ctypes.sizeof(WINDOWPLACEMENT)
            self.user32.GetWindowPlacement(hwnd, ctypes.byref(_placement))
            is_minimized = _placement.showCmd == SW_SHOWMINIMIZED
            is_foreground = (fg_hwnd == hwnd)

            if is_foreground and not is_minimized:
                # 窗口已在前台且非最小化，无需任何操作
                return True

            if is_minimized:
                # 最小化状态 → 直接恢复（不先最小化再恢复，避免闪烁）
                self.user32.ShowWindow(hwnd, SW_RESTORE)
                # 恢复后给 Qt/CEF 渲染引擎足够时间重绘内容
                time.sleep(0.8)
            else:
                # 窗口在后台但非最小化 → 用 SW_SHOW 直接显示（不要先最小化再恢复！）
                self.user32.ShowWindow(hwnd, SW_SHOW)
                time.sleep(0.3)

            # 策略2：允许当前进程设置前台窗口（绕过 Windows 前台锁定）
            SPI_SETFOREGROUNDLOCKTIMEOUT = 0x2001
            ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETFOREGROUNDLOCKTIMEOUT, 0, ctypes.c_void_p(0), 0x0002
            )
            self.user32.SetForegroundWindow(hwnd)
            self.user32.BringWindowToTop(hwnd)

            # 策略3：如果 SetForegroundWindow 失败，用 Alt 键技巧解锁前台
            fg_hwnd = self.user32.GetForegroundWindow()
            if fg_hwnd != hwnd:
                logger.info("SetForegroundWindow 未生效，尝试 Alt 键技巧")
                # 模拟 Alt 键按下释放，解锁前台窗口限制
                import ctypes.wintypes as wt
                VK_MENU = 0x12
                KEYEVENTF_KEYUP = 0x0002
                ctypes.windll.user32.keybd_event(VK_MENU, 0, 0, 0)
                ctypes.windll.user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
                time.sleep(0.1)
                self.user32.SetForegroundWindow(hwnd)
                self.user32.BringWindowToTop(hwnd)

            # ★ 等待窗口完全渲染（从最小化恢复时 CEF 内容需要更长时间）
            time.sleep(random.uniform(0.3, 0.5))

            # 判断成功标准：目标窗口存在且可见（非最小化、非隐藏）
            self.user32.GetWindowPlacement(hwnd, ctypes.byref(_placement))
            success = _placement.showCmd in {SW_SHOWNORMAL, SW_SHOWMAXIMIZED}
            if success:
                logger.info("窗口已激活到前台")
            else:
                logger.warning("窗口激活失败 (showCmd=%d)", _placement.showCmd)
            return success

        except Exception as e:
            logger.error("激活窗口异常: %s", e)
            return False

    def is_im_running(self):
        """检查目标软件是否在运行"""
        hwnd = self.find_im_window()
        return hwnd is not None and bool(self.user32.IsWindow(hwnd))

    # ====== 多微信窗口支持 ======

    def set_active_hwnd(self, hwnd):
        """设置当前激活的微信窗口句柄

        当 MessageMonitor 检测到某个微信收到消息时调用，
        后续所有 find_im_window() 会优先返回此句柄。
        同时更新 _hwnd_main，确保 clear_active_hwnd 后仍然指向正确的窗口。
        """
        if hwnd and self.user32.IsWindow(hwnd):
            # 如果切换到了不同的窗口，清除 render 缓存
            if self._active_hwnd != hwnd:
                self._hwnd_render = None
            self._active_hwnd = hwnd
            self._hwnd_main = hwnd  # 同步更新缓存，确保清除 active 后仍指向此窗口
            logger.info("激活微信窗口: hwnd=%s", hwnd)
        else:
            logger.warning("set_active_hwnd: 无效的窗口句柄 %s", hwnd)

    def get_active_hwnd(self):
        """获取当前激活的微信窗口句柄"""
        return self._active_hwnd

    def clear_active_hwnd(self):
        """清除激活的微信窗口句柄（处理完成后调用）"""
        self._active_hwnd = 0
        self._hwnd_render = None  # 清除 render 缓存，下次重新查找

    # ====== 多选窗口支持（enabled_hwnds） ======

    def is_hwnd_enabled(self, hwnd):
        """判断某窗口是否在启用回复列表中

        enabled_hwnds 为空时=全部窗口都回复（返回 True）
        enabled_hwnds 非空时=只有集合中的窗口才回复
        """
        from core import globals as G
        if not G.enabled_hwnds:
            return True  # 空集合=全部启用
        return hwnd in G.enabled_hwnds

    def toggle_hwnd_enabled(self, hwnd):
        """切换某窗口的启用/禁用状态

        返回切换后的状态: True=已启用, False=已禁用
        """
        from core import globals as G
        if hwnd in G.enabled_hwnds:
            G.enabled_hwnds.discard(hwnd)
            return False
        else:
            G.enabled_hwnds.add(hwnd)
            return True

    def enable_all_hwnds(self):
        """启用所有窗口回复（清空 enabled_hwnds，空=全部启用）"""
        from core import globals as G
        G.enabled_hwnds.clear()

    def get_enabled_hwnds(self):
        """获取启用回复的窗口句柄集合"""
        from core import globals as G
        return list(G.enabled_hwnds)

    def find_all_im_windows(self):
        """查找所有微信主窗口

        返回 list of dict: [{"hwnd": int, "pid": int, "title": str, "rect": tuple}, ...]
        每个微信登录实例对应一个独立窗口

        新版微信每个进程有多个顶层窗口，按 PID 分组后评分选主窗口。
        """
        candidates = self._collect_target_windows()
        # 按 PID 分组，每组选出主窗口
        pid_groups = {}
        for c in candidates:
            pid_buf = wintypes.DWORD()
            self.user32.GetWindowThreadProcessId(c["hwnd"], ctypes.byref(pid_buf))
            pid = pid_buf.value
            if pid not in pid_groups:
                pid_groups[pid] = []
            pid_groups[pid].append((c, pid))

        result = []
        fg_hwnd = self.user32.GetForegroundWindow()
        for pid, windows in pid_groups.items():
            best = None
            best_score = -999
            for c, _ in windows:
                score = self._score_window(c, fg_hwnd)
                if score > best_score:
                    best_score = score
                    best = c
            if best:
                # 自定义平台（如 Soul）：按锁定的标题核心/类名过滤，
                # 避免把 Docker、其他 Chromium 窗口当成聊天窗口。
                if self._custom_window_class or self._custom_window_title:
                    if not self._is_valid_main_window(best["hwnd"]):
                        continue
                result.append({
                    "hwnd": best["hwnd"],
                    "pid": pid,
                    "title": best["title"],
                    "rect": best["rect"],
                    "width": best.get("normal_width", best["width"]),
                    "height": best.get("normal_height", best["height"]),
                })
        return result

    # ====== DPI 缩放检测 ======

    def set_dpi_scale_mode(self, mode):
        """设置 DPI 缩放模式

        Args:
            mode: "auto" = 自动检测，或 1.0/1.25/1.5/1.75/2.0 等数值
        """
        self._dpi_scale_mode = mode
        self._dpi_scale_cache = None  # 清除缓存，下次重新检测
        logger.info("DPI 缩放模式设置为: %s", mode)

    def get_dpi_scale_mode(self):
        """获取当前 DPI 缩放模式设置"""
        return self._dpi_scale_mode

    def get_dpi_scale(self, hwnd=None, fresh=False):
        """获取当前 DPI 缩放比例

        优先级：
        1. 如果手动设置了非 "auto" 模式，直接返回设定值
        2. 自动检测：通过窗口实际尺寸反推 DPI 缩放

        Args:
            hwnd: 目标窗口句柄（不传则自动查找）
            fresh: True=跳过缓存强制实时检测（用于新平台框选），False=走缓存（微信日常用）

        Returns:
            float: 缩放比例，1.0=100%, 1.25=125%, 1.5=150%, 2.0=200%
        """
        # 手动模式：直接返回设定值
        if self._dpi_scale_mode != "auto":
            try:
                return float(self._dpi_scale_mode)
            except (ValueError, TypeError):
                pass

        # 自动检测模式
        hwnd = hwnd or self.find_im_window()
        if not hwnd:
            return 1.0

        # 缓存检查（同一窗口不重复检测）；fresh=True 时跳过缓存
        if not fresh and self._dpi_scale_cache is not None and self._dpi_scale_hwnd == hwnd:
            return self._dpi_scale_cache

        scale = self._detect_dpi_scale(hwnd)
        self._dpi_scale_cache = scale
        self._dpi_scale_hwnd = hwnd
        logger.info("自动检测 DPI 缩放: %.0f%% (窗口 %dx%d)%s", scale * 100,
                     *self.get_window_size(hwnd), " [fresh]" if fresh else "")
        return scale

    def _detect_dpi_scale(self, hwnd):
        """检测 DPI 缩放比例

        进程已声明 DPI 感知时，优先直接查询 GetDpiForWindow（最准确）。
        未声明感知的环境回退到「窗口尺寸反推」的启发式，兼容旧行为。
        """
        # 直接向系统查询（仅当本进程已 DPI 感知时结果才可信）
        try:
            awareness = ctypes.c_int(0)
            ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness))
            get_dpi = getattr(self.user32, "GetDpiForWindow", None)
            if awareness.value != 0 and get_dpi:
                dpi = get_dpi(hwnd)
                if dpi:
                    return dpi / 96.0
        except Exception:
            pass

        try:
            # 优先使用 WINDOWPLACEMENT 的正常尺寸（不受最小化/最大化影响）
            placement = self._get_window_placement(hwnd)
            if placement:
                nr = placement.rcNormalPosition
                win_w = nr.right - nr.left
                win_h = nr.bottom - nr.top
            else:
                rect = self.get_window_rect(hwnd)
                if not rect:
                    return 1.0
                win_w = rect[2] - rect[0]
                win_h = rect[3] - rect[1]

            if win_w < 100 or win_h < 100:
                return 1.0

            # 用宽度和高度分别计算缩放比，取平均值
            scale_w = win_w / self._BASE_WIN_W
            scale_h = win_h / self._BASE_WIN_H
            raw_scale = (scale_w + scale_h) / 2

            # 对齐到标准缩放档位（取最接近的）
            closest = min(self._STANDARD_SCALES, key=lambda s: abs(s - raw_scale))

            # 日志：如果检测值和标准档位偏差较大，提示可能不准确
            if abs(raw_scale - closest) > 0.15:
                logger.warning(
                    "DPI 检测值 %.2f 与标准档位 %.2f 偏差较大，"
                    "可能窗口被用户调整过大小，建议手动指定缩放比例",
                    raw_scale, closest
                )

            return closest
        except Exception as e:
            logger.error("DPI 缩放检测失败: %s", e)
            return 1.0

    def _s(self, value, hwnd=None):
        """将基准像素偏移量按 DPI 缩放调整（内部辅助方法）

        Args:
            value: 100% 缩放下的基准像素偏移量
            hwnd: 目标窗口句柄（用于检测 DPI）

        Returns:
            int: 调整后的像素偏移量
        """
        scale = self.get_dpi_scale(hwnd)
        return int(value * scale)

    # ====== 自定义窗口区域（可视化框选）======

    def set_custom_regions(self, regions, base_size=None):
        """设置自定义窗口区域

        Args:
            regions: dict or None
                {
                    "contact_list": {"x": 68, "y": 41, "w": 163, "h": 563},
                    ...
                }
                坐标为相对于窗口左上角的偏移量。
            base_size: 框选时的窗口尺寸 {"w": int, "h": int}
                       运行时按“当前尺寸 / base_size”缩放区域。
                       为空时回退到旧的 761×616 基准。
           传 None 清除自定义区域，回退到默认锚点模式。
        """
        self._custom_regions = regions
        self._custom_base_size = base_size if regions else None
        if regions:
            logger.info("自定义窗口区域已启用: %d 个区域, 基准尺寸=%s",
                        len(regions), self._custom_base_size)
        else:
            logger.info("自定义窗口区域已清除，回退到默认锚点模式")

    def _custom_scale(self, hwnd=None):
        """返回自定义区域的 (scale_x, scale_y)。

        以框选时的窗口尺寸为基准；没有保存尺寸时保持旧行为（761×616）。
        """
        win_w, win_h = self.get_window_size(hwnd)
        base = self._custom_base_size or {}
        base_w = int(base.get("w") or self._BASE_WIN_W) or self._BASE_WIN_W
        base_h = int(base.get("h") or self._BASE_WIN_H) or self._BASE_WIN_H
        scale_x = win_w / base_w if base_w > 0 else 1.0
        scale_y = win_h / base_h if base_h > 0 else 1.0
        return scale_x, scale_y

    def get_custom_base_size(self):
        return dict(self._custom_base_size) if self._custom_base_size else None

    def set_custom_window(self, class_name=None, title=None):
        """设置自定义目标窗口标识

        设置后 find_im_window() 和 find_all_im_windows() 会优先用这个标识查找窗口。
        传 None 清除，回退到默认微信窗口类名。

        Args:
            class_name: 窗口类名，如 "Qt51514QWindowIcon"
            title: 窗口标题，如 "微信"
        """
        self._custom_window_class = class_name
        self._custom_window_title = title
        # 清除缓存的窗口句柄，强制重新查找
        self._hwnd_main = None
        self._hwnd_render = None
        # 清除 DPI 缓存，强制重新检测（窗口可能换了，缩放比例可能不同）
        self._dpi_scale_cache = None
        self._dpi_scale_hwnd = None
        if class_name or title:
            logger.info("自定义目标窗口: class=%s, title=%s", class_name, title)
        else:
            logger.info("自定义目标窗口已清除，回退到默认微信窗口")

    def get_custom_window(self):
        """获取自定义目标窗口标识"""
        return {"class_name": self._custom_window_class, "title": self._custom_window_title}

    def get_custom_regions(self):
        """获取当前自定义窗口区域配置"""
        return self._custom_regions

    def _get_custom_rect(self, region_key, hwnd=None):
        """从自定义区域配置中获取屏幕坐标矩形

        自定义区域存储的是相对于窗口左上角的偏移量，
        运行时加上窗口实际位置得到屏幕坐标。
        支持窗口移动和缩放：偏移量按当前窗口尺寸与基准尺寸的比例自动缩放。

        Returns:
            (left, top, right, bottom) or None
        """
        if not self._custom_regions:
            return None
        region = self._custom_regions.get(region_key)
        if not region:
            return None

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        win_left, win_top, win_right, win_bottom = rect
        win_w = win_right - win_left
        win_h = win_bottom - win_top

        # 按当前窗口尺寸与框选时尺寸的比例缩放偏移量和大小
        scale_x, scale_y = self._custom_scale(hwnd)

        x = win_left + int(region["x"] * scale_x)
        y = win_top + int(region["y"] * scale_y)
        w = int(region["w"] * scale_x)
        h = int(region["h"] * scale_y)

        return (x, y, x + w, y + h)

    # ====== 区域坐标（锚点模式：固定边用像素偏移，跟随边锚定到窗口边缘）======
    # 基准窗口: 761×616（100% 缩放），所有偏移量从该尺寸的像素值换算而来
    # DPI 缩放感知：所有固定偏移量乘以 get_dpi_scale() 进行自适应
    # [1][2][4]: 比例区域改用锚点模式（只有指定边跟随窗口）
    # [3][5]: 固定像素大小不变

    def get_contact_list_rect(self, hwnd=None):
        """
        获取联系人列表区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("contact_list", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        left, top, right, bottom = rect

        cl = left + self._s(68, hwnd)
        cr = left + self._s(231, hwnd)
        ct = top + self._s(41, hwnd)
        cb = bottom - self._s(12, hwnd)

        return (cl, ct, cr, cb)

    def get_input_box_rect(self, hwnd=None):
        """
        获取输入框矩形区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("input_box", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        left, top, right, bottom = rect

        ibl = left + self._s(273, hwnd)
        ibr = right - self._s(32, hwnd)
        chat_bottom = bottom - self._s(124, hwnd)
        cy = chat_bottom + self._s(32, hwnd)
        UP_H = self._s(19, hwnd); DOWN_H = self._s(36, hwnd)

        return (ibl, cy - UP_H, ibr, cy + DOWN_H)

    def get_input_box_pos(self, hwnd=None):
        """获取输入框中心位置（向后兼容）"""
        r = self.get_input_box_rect(hwnd)
        if not r:
            return None
        return ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)

    def get_chat_button_rect(self, hwnd=None):
        """
        获取左侧导航栏的「聊天」按钮矩形区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("chat_button", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        left, top, right, bottom = rect

        cx = left + self._s(38, hwnd)
        cy = top + self._s(115, hwnd)
        hw = self._s(16, hwnd)
        hh = self._s(14, hwnd)
        return (cx - hw, cy - hh, cx + hw, cy + hh)

    def get_icon_bar_rect(self, hwnd=None):
        """
        获取左侧图标栏区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("icon_bar", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        left, top, right, bottom = rect

        il = left + self._s(8, hwnd)
        ir = left + self._s(69, hwnd)
        it = top
        ib = bottom - self._s(6, hwnd)

        return (il, it, ir, ib)

    def get_chat_area_rect(self, hwnd=None):
        """
        获取聊天内容区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("chat_area", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None
        left, top, right, bottom = rect

        chl = left + self._s(236, hwnd)
        cht = top + self._s(31, hwnd)
        chr_ = right - self._s(8, hwnd)
        chb = bottom - self._s(124, hwnd)

        return (chl, cht, chr_, chb)

    def get_three_dots_rect(self, hwnd=None):
        """
        获取右上角三个点按钮矩形区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("three_dots", hwnd)
        if custom:
            return custom

        chat_rect = self.get_chat_area_rect(hwnd)
        if not chat_rect:
            return None

        chat_left, chat_top, chat_right, chat_bottom = chat_rect
        scale = self.get_dpi_scale(hwnd)
        cx = chat_right - int(30.5 * scale)
        cy = chat_top + int(25.5 * scale)
        half = int(13.5 * scale)
        return (int(cx - half), int(cy - half), int(cx + half), int(cy + half))

    def get_avatar_button_rect(self, hwnd=None):
        """
        获取右上角头像/添加按钮矩形区域（屏幕坐标）
        优先使用自定义框选区域，否则用锚点模式 + DPI 自适应
        """
        custom = self._get_custom_rect("avatar_button", hwnd)
        if custom:
            return custom

        chat_rect = self.get_chat_area_rect(hwnd)
        if not chat_rect:
            return None

        chat_left, chat_top, chat_right, chat_bottom = chat_rect
        scale = self.get_dpi_scale(hwnd)
        cx = chat_right - int(213.5 * scale)
        cy = chat_top + int(81.5 * scale)
        half = int(15.5 * scale)
        return (int(cx - half), int(cy - half), int(cx + half), int(cy + half))

    def get_contact_id_screenshot_rect(self, hwnd=None):
        """
        获取联系号识别的截图范围（屏幕坐标）- 7号框 + DPI 自适应
        优先使用自定义框选区域，否则用锚点模式
        上边和右边与3号框（聊天区）重合，左边 = 聊天区左边
        返回 (left, top, right, bottom)
        """
        custom = self._get_custom_rect("contact_id_screenshot", hwnd)
        if custom:
            return custom

        rect = self.get_window_rect(hwnd)
        if not rect:
            return None

        left, top, right, bottom = rect
        scale = self.get_dpi_scale(hwnd)
        h = bottom - top  # 窗口高度

        chat_rect = self.get_chat_area_rect(hwnd)
        if not chat_rect:
            return None
        chat_left, chat_top, chat_right, chat_bottom = chat_rect

        # 7号框：上边和右边与3号框重合，左边 = 聊天区左边
        # 偏移量按 DPI 缩放调整
        box_left = chat_left
        box_right = chat_right
        box_top = chat_top
        base_124 = int(124 * scale)
        box_bottom = chat_top + int((h - base_124 - chat_top) * 0.35) + int(145 * scale) + int((h - base_124 - chat_top) // 2) - int(76 * scale)

        return (int(box_left), int(box_top), int(box_right), int(box_bottom))

    # ====== OpenCV 气泡检测参数（裁剪区域 + 双线位置）======

    def get_bubble_crop_params(self, hwnd=None):
        """获取 OpenCV 气泡检测的裁剪参数

        优先使用自定义框选区域 "bubble_crop"，
        否则用默认硬编码值（基于 100% 缩放下的像素偏移）。

        框选语义：用户框选的是"气泡检测的有效区域"（要保留的部分），
        裁剪参数 = 聊天区边界 - 有效区域边界。

        Returns:
            dict: {"top": int, "left": int, "right": int}
                  top: 从顶部裁掉多少像素（去掉工具栏）
                  left: 从左侧裁掉多少像素（去掉头像列）
                  right: 从右侧裁掉多少像素（去掉边距）
            或 None（无法获取时）
        """
        # 自定义模式
        if self._custom_regions and self._custom_regions.get("bubble_crop"):
            region = self._custom_regions["bubble_crop"]
            chat_rect = self.get_chat_area_rect(hwnd)
            if not chat_rect:
                return None
            win_rect = self.get_window_rect(hwnd)
            if not win_rect:
                return None

            scale_x, scale_y = self._custom_scale(hwnd)

            # 框选区域在窗口中的实际像素位置（缩放后）
            region_x = int(region["x"] * scale_x)
            region_y = int(region["y"] * scale_y)
            region_w = int(region["w"] * scale_x)
            region_h = int(region["h"] * scale_y)

            # 聊天区相对窗口的偏移
            chat_left_in_win = chat_rect[0] - win_rect[0]
            chat_top_in_win = chat_rect[1] - win_rect[1]
            chat_right_in_win = chat_rect[2] - win_rect[0]
            chat_bottom_in_win = chat_rect[3] - win_rect[1]

            # 裁剪参数 = 聊天区边界 - 有效区域边界
            top = max(0, region_y - chat_top_in_win)
            left = max(0, region_x - chat_left_in_win)
            right = max(0, chat_right_in_win - (region_x + region_w))

            return {"top": top, "left": left, "right": right}

        # 默认模式：用硬编码值 × DPI 缩放
        scale = self.get_dpi_scale(hwnd)
        return {
            "top": int(65 * scale),
            "left": int(53 * scale),
            "right": int(61 * scale),
        }

    def get_bubble_lines(self, hwnd=None):
        """获取 OpenCV 气泡检测的双线位置（左右分界线）

        优先使用自定义框选的 "bubble_left_line" 和 "bubble_right_line"，
        否则用默认硬编码值。

        竖线类型存储格式：{x: 相对窗口偏移量, type:'line'}
        矩形类型存储格式：{x, y, w, h, type:'rect'}

        Returns:
            dict: {"right_margin": int, "left_margin": int}
                  right_margin: 右线距裁剪后图像右边缘的像素距离（self 消息判断线）
                  left_margin: 左线距裁剪后图像左边缘的像素距离（other 消息判断线）
        """
        scale = self.get_dpi_scale(hwnd)

        # 自定义模式
        if self._custom_regions:
            right_margin = None
            left_margin = None

            # 获取裁剪参数（计算竖线在裁剪后图像中的位置需要用到）
            crop = self.get_bubble_crop_params(hwnd)
            # 获取聊天区矩形（用于计算竖线相对聊天区的偏移）
            chat_rect = self.get_chat_area_rect(hwnd)
            win_rect = self.get_window_rect(hwnd)

            logger.info("[get_bubble_lines] 自定义模式: crop=%s, chat_rect=%s, win_rect=%s, hwnd=%s",
                        crop, chat_rect, win_rect, hwnd)

            if crop and chat_rect and win_rect:
                win_w, win_h = self.get_window_size(hwnd)
                scale_x, _scale_y = self._custom_scale(hwnd)

                # 聊天区左边相对窗口的偏移（缩放后的实际像素）
                chat_left_in_win = chat_rect[0] - win_rect[0]

                logger.info("[get_bubble_lines] win_w=%d, scale_x=%.3f, chat_left_in_win=%d, crop_left=%s",
                            win_w, scale_x, chat_left_in_win, crop.get("left"))

                if self._custom_regions.get("bubble_right_line"):
                    r = self._custom_regions["bubble_right_line"]
                    # 竖线 x 是相对窗口的偏移量（基准尺寸下），缩放后为实际像素
                    line_x_in_win = int(r["x"] * scale_x)
                    # 竖线在裁剪后图像中的 x = 竖线相对窗口 - 聊天区左边相对窗口 - 裁剪参数left
                    line_x_in_img = line_x_in_win - chat_left_in_win - crop["left"]
                    # 裁剪后图像宽度 = 聊天区宽度 - 裁剪left - 裁剪right
                    img_w = (chat_rect[2] - chat_rect[0]) - crop["left"] - crop["right"]
                    right_margin = max(1, img_w - line_x_in_img)
                    logger.info("[get_bubble_lines] 右线: r_x=%d, line_x_in_win=%d, line_x_in_img=%d, img_w=%d → right_margin=%d",
                                r["x"], line_x_in_win, line_x_in_img, img_w, right_margin)

                if self._custom_regions.get("bubble_left_line"):
                    r = self._custom_regions["bubble_left_line"]
                    line_x_in_win = int(r["x"] * scale_x)
                    line_x_in_img = line_x_in_win - chat_left_in_win - crop["left"]
                    left_margin = max(1, line_x_in_img)
                    logger.info("[get_bubble_lines] 左线: r_x=%d, line_x_in_win=%d, line_x_in_img=%d → left_margin=%d",
                                r["x"], line_x_in_win, line_x_in_img, left_margin)

            else:
                logger.warning("[get_bubble_lines] crop/chat_rect/win_rect 有 None，走默认值! crop=%s, chat_rect=%s, win_rect=%s",
                               crop, chat_rect, win_rect)

            if right_margin is not None or left_margin is not None:
                result = {
                    "right_margin": right_margin if right_margin is not None else int(27 * scale),
                    "left_margin": left_margin if left_margin is not None else int(12 * scale),
                }
                logger.info("[get_bubble_lines] 返回自定义值: %s", result)
                return result

        # 默认模式
        result = {
            "right_margin": int(27 * scale),
            "left_margin": int(12 * scale),
        }
        logger.info("[get_bubble_lines] 返回默认值: %s", result)
        return result

    def get_ocr_name_bar_rect(self, hwnd=None):
        """获取 OCR 名称栏裁切区域（相对于聊天截图的像素坐标）

        优先使用自定义框选区域 "ocr_name_bar"，
        否则用默认值（top=4, height=48, width=308）。

        Returns:
            dict: {"top": int, "height": int, "width": int}
        """
        scale = self.get_dpi_scale(hwnd)

        if self._custom_regions and self._custom_regions.get("ocr_name_bar"):
            region = self._custom_regions["ocr_name_bar"]
            # 框选区域存储的是相对于窗口左上角的偏移量
            # 需要转换为相对于聊天截图的坐标
            chat_rect = self.get_chat_area_rect(hwnd)
            if chat_rect:
                scale_x, scale_y = self._custom_scale(hwnd)
                rel_y = int(region["y"] * scale_y) - (chat_rect[1] - self.get_window_rect(hwnd)[1])
                rel_x = int(region["x"] * scale_x) - (chat_rect[0] - self.get_window_rect(hwnd)[0])
                return {
                    "top": max(0, rel_y),
                    "height": int(region["h"] * scale_y),
                    "width": int(region["w"] * scale_x),
                }

        # 默认值
        return {
            "top": int(4 * scale),
            "height": int(48 * scale) - int(4 * scale),
            "width": int(308 * scale),
        }

    def get_red_dot_sidebar_range(self, hwnd=None):
        """获取红点检测的侧边栏 X 范围（相对于联系人列表截图）

        优先使用自定义框选区域 "red_dot_sidebar"，
        否则用默认值 X=30-70。

        Returns:
            dict: {"left": int, "right": int}
        """
        scale = self.get_dpi_scale(hwnd)

        if self._custom_regions and self._custom_regions.get("red_dot_sidebar"):
            region = self._custom_regions["red_dot_sidebar"]
            contact_rect = self.get_contact_list_rect(hwnd)
            if contact_rect:
                # 框选的是红点在联系人列表内的 X 范围
                scale_x, _scale_y = self._custom_scale(hwnd)
                rel_x = int(region["x"] * scale_x) - (contact_rect[0] - self.get_window_rect(hwnd)[0])
                rel_w = int(region["w"] * scale_x)
                return {"left": max(0, rel_x), "right": rel_x + rel_w}

        # 默认值
        return {"left": int(30 * scale), "right": int(70 * scale)}
