# -*- coding: utf-8 -*-
"""
执行层 - RPA 操作

核心改进（v2 - 进程隔离）：
  - 所有键盘发送操作放在独立子进程中执行
  - 即使 Interception 驱动导致子进程崩溃（Access Violation 0xC0000005），主进程完全不受影响
  - 子进程崩溃后自动重启
  - 通信协议：stdin/stdout JSON

输入方式：Interception 键盘驱动 + 五笔86编码（WindInput RPC）
  - 子进程通过 Interception 驱动发送 PS/2 Set 2 硬件扫描码
  - 汉字通过 WindInput RPC 查询五笔86编码，100% 准确
  - 中文标点通过 DIRECT_PUNCT / SHIFT_PUNCT 映射
  - 系统输入法需切换到 WindInput (Lin渊五笔)

鼠标操作通过子进程 Interception 驱动（贝塞尔曲线轨迹）。
"""
import json
import logging
import os
import queue
import random
import subprocess
import sys
import time
import threading
import ctypes

logger = logging.getLogger("rpa")

# type_helper.log 日志轮转参数
_TYPE_HELPER_LOG_MAX_BYTES = 5 * 1024 * 1024  # 5MB
_TYPE_HELPER_LOG_BACKUP_COUNT = 3


def _open_type_helper_log(log_path: str):
    """打开 type_helper.log，超过 5MB 时自动轮转（保留 3 个备份）"""
    try:
        if os.path.exists(log_path) and os.path.getsize(log_path) >= _TYPE_HELPER_LOG_MAX_BYTES:
            # 轮转：.3→删除, .2→.3, .1→.2, 当前→.1
            for i in range(_TYPE_HELPER_LOG_BACKUP_COUNT, 0, -1):
                src = f"{log_path}.{i}" if i > 1 else log_path
                dst = f"{log_path}.{i + 1}"
                if os.path.exists(dst):
                    os.remove(dst)
                if os.path.exists(src):
                    os.rename(src, dst)
            # 当前文件已 rename 到 .1，重新创建
    except Exception:
        pass  # 轮转失败不影响正常写入
    return open(log_path, 'a', encoding='utf-8')


# 中文标点映射 - 不需要 Shift
DIRECT_PUNCT = {
    '，': ',',
    '。': '.',
    '；': ';',
}

# 中文标点映射 - 需要 Shift
SHIFT_PUNCT = {
    '！': '1',
    '？': '?',
    '（': '9',
    '）': '0',
}



class RPAExecutor:
    """RPA 操作执行器 - 进程隔离的键盘输入（Interception + 五笔）"""

    def __init__(self, window_helper):
        self.wh = window_helper
        self._helper_process = None  # 子进程
        self._helper_lock = threading.Lock()  # 保护子进程操作
        self._helper_ready = False  # 子进程是否已就绪
        self._wubi_table = None  # 五笔码表缓存
        self._output_queue = None   # 持久输出队列（子进程启动时创建）
        self._stop_check = None  # 停止检查回调函数
    
    def set_stop_check(self, callback):
        """设置停止检查回调函数，返回 True 表示应该停止"""
        self._stop_check = callback
        self._output_done = None    # 持久读取完成信号

    # ====== 五笔码表 ======

    def _load_wubi(self):
        """加载五笔86码表（主进程用，仅用于预览/估算等场景）

        实际打字编码查询在子进程 type_helper.py 中完成。
        这里从系统五笔词库解析，不依赖本地 JSON 文件。
        """
        if self._wubi_table is not None:
            return True
        try:
            import struct
            lex_path = r'C:\Windows\InputMethod\CHS\ChsWubiNew.lex'
            if not os.path.isfile(lex_path):
                lex_path = r'C:\Windows\InputMethod\CHS\ChsWubi.lex'
            if not os.path.isfile(lex_path):
                logger.warning("系统五笔词库不存在，主进程码表不可用")
                return False

            with open(lex_path, 'rb') as f:
                data = f.read()
            if data[:8] != b'imscwubi':
                logger.warning("系统五笔词库格式不正确")
                return False

            index_offset = struct.unpack_from('<I', data, 0x0C)[0]
            table_offset = struct.unpack_from('<I', data, 0x10)[0]
            alpha_offsets = [struct.unpack_from('<I', data, index_offset + i * 4)[0] for i in range(26)]

            table = {}
            for alpha_idx in range(26):
                start_off = alpha_offsets[alpha_idx]
                end_off = alpha_offsets[alpha_idx + 1] if alpha_idx + 1 < 26 else len(data) - table_offset
                off = table_offset + start_off
                end = table_offset + end_off
                while off < end:
                    if off + 6 > len(data):
                        break
                    length = struct.unpack_from('<H', data, off)[0]
                    if length == 0 or length > 500:
                        break
                    code_length = struct.unpack_from('<H', data, off + 4)[0]
                    code_chars = [chr(struct.unpack_from('<H', data, off + 6 + j * 2)[0]) for j in range(min(code_length, 4))]
                    code = ''.join(code_chars)
                    text_start = off + 6 + 8
                    text_end = off + length
                    text_bytes = data[text_start:text_end]
                    if len(text_bytes) >= 2 and text_bytes[-2:] == b'\x00\x00':
                        text_bytes = text_bytes[:-2]
                    if text_bytes:
                        text = text_bytes.decode('utf-16-le', errors='replace')
                        if text not in table or len(code) < len(table[text]):
                            table[text] = code
                    off += length

            self._wubi_table = table
            logger.info("五笔码表从系统词库加载成功 (%d 字/词组)", len(table))
            return True
        except Exception as e:
            logger.error("五笔码表加载失败: %s", e)
            return False

    def _text_to_wubi_chars(self, text):
        """将文本转换为五笔编码字符列表

        返回: [{"c": "字", "code": "wubi"}, ...]
        无五笔编码的字符 code 为空字符串（子进程会用 SendInput Unicode 补充输入）
        """
        if not self._load_wubi():
            # 码表加载失败，全部返回空编码
            return [{"c": c, "code": ""} for c in text]

        result = []
        for char in text:
            code = self._wubi_table.get(char, '')
            result.append({"c": char, "code": code})
        return result

    # ====== 子进程管理 ======

    def _get_python_exe(self):
        """获取当前运行中的 Python 解释器路径（仅开发环境使用）"""
        return sys.executable

    def _get_helper_exe(self):
        """获取 type_helper 可执行文件路径。

        打包后：返回 type_helper.exe 的绝对路径
        开发环境：返回 None（用 python.exe 执行 .py）

        打包后目录结构:
          resources/python/main.exe          (主后端)
          resources/python/type_helper/type_helper.exe  (RPA 子进程)
        """
        if getattr(sys, 'frozen', False):
            # sys.executable = resources/python/main.exe
            # type_helper 在同级目录的 type_helper/ 子文件夹
            base_dir = os.path.dirname(sys.executable)
            helper_exe = os.path.join(base_dir, 'type_helper', 'type_helper.exe')
            if os.path.isfile(helper_exe):
                return helper_exe
            # 备选：可能在 _internal 目录下
            meipass = getattr(sys, '_MEIPASS', None)
            if meipass:
                helper_exe2 = os.path.join(meipass, 'type_helper', 'type_helper.exe')
                if os.path.isfile(helper_exe2):
                    return helper_exe2
            logger.warning("打包环境中未找到 type_helper.exe: %s", helper_exe)
        return None

    def _send_to_helper(self, cmd_dict, idle_timeout=30):
        """向子进程发送指令并等待结果（支持进度心跳）。

        空闲超时模式：
          - 只要子进程持续输出（进度心跳/最终结果），就不会超时
          - 只有超过 idle_timeout 秒没有任何输出，才判定为卡死
          - 进度心跳格式: {"status":"progress","typed":N,"total":M}

        返回 dict: {"status": "ok", ...} 或 {"status": "error", "message": "..."}
        如果子进程崩溃返回 None。
        """
        with self._helper_lock:
            # 在锁内检查/启动子进程，确保原子性
            proc = self._get_or_start_helper()
            if proc is None:
                return {"status": "error", "message": "子进程不可用"}

            try:
                # 发送指令
                cmd_json = json.dumps(cmd_dict, ensure_ascii=False) + "\n"
                proc.stdin.write(cmd_json)
                proc.stdin.flush()

                # 持续读取输出（支持多行进度心跳），直到拿到最终结果或空闲超时
                final_result = self._read_with_heartbeat(proc, idle_timeout)

                if final_result is None:
                    logger.error("子进程响应超时或崩溃")
                    # 清理已死的子进程
                    self._cleanup_dead_helper()
                    return None  # 子进程可能崩溃了

                return final_result

            except (BrokenPipeError, ConnectionError, OSError) as e:
                logger.error("与子进程通信失败 (可能崩溃): %s", e)
                self._cleanup_dead_helper()
                return None
            except json.JSONDecodeError as e:
                logger.error("子进程响应格式错误: %s", e)
                return {"status": "error", "message": f"子进程响应格式错误: {e}"}
            except Exception as e:
                logger.error("发送指令异常: %s", e)
                return {"status": "error", "message": str(e)}

    def _get_or_start_helper(self):
        """在锁内获取或启动子进程。返回 Popen 对象或 None。"""
        if self._helper_process is not None:
            ret = self._helper_process.poll()
            if ret is not None:
                logger.warning("子进程已退出 (code=%d)，准备重启", ret)
                self._helper_process = None
                self._helper_ready = False
                self._output_queue = None
                self._output_done = None
            else:
                return self._helper_process

        # 启动新子进程
        try:
            helper_exe = self._get_helper_exe()
            helper_env = dict(os.environ)
            helper_env.setdefault("PYTHONIOENCODING", "utf-8")

            if helper_exe:
                # 打包环境：直接运行 type_helper.exe
                # 日志放在 main.exe 同级的 logs/ 目录
                main_dir = os.path.dirname(sys.executable)
                log_dir = os.path.join(main_dir, 'logs')
                os.makedirs(log_dir, exist_ok=True)
                stderr_log = _open_type_helper_log(os.path.join(log_dir, 'type_helper.log'))

                proc = subprocess.Popen(
                    [helper_exe],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=stderr_log,
                    text=True,
                    encoding='utf-8',
                    bufsize=1,
                    cwd=main_dir,
                    env=helper_env,
                )
            else:
                # 开发环境：用 python.exe 执行 type_helper.py
                python_exe = self._get_python_exe()
                rpa_dir = os.path.dirname(os.path.abspath(__file__))
                helper_script = os.path.join(rpa_dir, 'type_helper.py')

                log_dir = os.path.join(rpa_dir, '..', 'logs')
                os.makedirs(log_dir, exist_ok=True)
                stderr_log = _open_type_helper_log(os.path.join(log_dir, 'type_helper.log'))

                proc = subprocess.Popen(
                    [python_exe, helper_script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=stderr_log,
                    text=True,
                    encoding='utf-8',
                    bufsize=1,
                    cwd=rpa_dir,
                    env=helper_env,
                )

            # 等待子进程发送就绪信号（最多 5 秒）
            ready_line = None
            try:
                ready_line = proc.stdout.readline()
                if ready_line:
                    ready_data = json.loads(ready_line.strip())
                    if ready_data.get("status") == "ready":
                        driver_type = ready_data.get("driver", "unknown")
                        self._helper_process = proc
                        self._helper_ready = True

                        # 创建持久读取器：一个线程持续读 stdout，所有命令共用
                        self._output_queue = queue.Queue()
                        self._output_done = threading.Event()

                        def _reader():
                            try:
                                for line in proc.stdout:
                                    self._output_queue.put(line)
                            except Exception:
                                pass
                            finally:
                                self._output_done.set()

                        t = threading.Thread(target=_reader, daemon=True)
                        t.start()

                        logger.info("输入子进程就绪 (方式: %s)", driver_type)
                        return proc
                    else:
                        logger.warning("子进程异常就绪: %s", ready_data)
                else:
                    logger.warning("子进程没有发送就绪信号")
            except Exception as e:
                logger.error("解析子进程就绪信号失败: %s", e)

            # 启动失败
            try:
                proc.kill()
            except Exception:
                pass
            return None

        except Exception as e:
            logger.error("启动输入子进程失败: %s", e)
            return None

    def _cleanup_dead_helper(self):
        """清理已死的子进程。"""
        if self._helper_process is not None:
            try:
                self._helper_process.stdin.close()
            except Exception:
                pass
            self._helper_process = None
            self._helper_ready = False
            self._output_queue = None
            self._output_done = None

    def _read_with_heartbeat(self, proc, idle_timeout):
        """从子进程持续读取输出，支持进度心跳（空闲超时模式）。

        使用共享的持久读取器（_output_queue / _output_done），
        所有命令共用同一个读取线程和队列，不会出现多线程抢管道的问题。

        返回最终的 result dict（status=ok/error），超时返回 None。
        """
        q = self._output_queue
        done_event = self._output_done

        if q is None:
            logger.error("持久读取器未初始化")
            return None

        last_output_time = time.time()
        final_result = None

        while True:
            # 检查是否应该停止
            if self._should_stop():
                logger.info("收到停止信号，中断子进程等待，杀掉子进程")
                self._kill_helper()
                return {"status": "error", "message": "stopped"}

            # 检查空闲超时
            if time.time() - last_output_time > idle_timeout:
                logger.warning("子进程空闲超时 (%ds)，可能卡死", idle_timeout)
                return None

            # 从队列取一行（短超时，避免死等）
            try:
                line = q.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                msg = json.loads(line.strip())
            except json.JSONDecodeError:
                # 非JSON行，跳过但更新时间
                last_output_time = time.time()
                continue

            status = msg.get("status", "")

            if status == "progress":
                typed = msg.get("typed", 0)
                total = msg.get("total", 0)
                failed = msg.get("failed", 0)
                logger.debug(
                    "输入进度: %d/%d 字 (失败 %d), 持续工作中...",
                    typed, total, failed
                )
                last_output_time = time.time()

            elif status in ("ok", "error", "pong"):
                final_result = msg
                break

            else:
                final_result = msg
                break

        return final_result

    def _kill_helper(self):
        """终止子进程。"""
        # 尝试非阻塞获取锁（避免与 _send_to_helper 死锁）
        if self._helper_lock.acquire(blocking=False):
            try:
                if self._helper_process is not None:
                    try:
                        self._helper_process.terminate()
                        self._helper_process.wait(timeout=3)
                    except Exception:
                        try:
                            self._helper_process.kill()
                        except Exception:
                            pass
                    self._cleanup_dead_helper()
            finally:
                self._helper_lock.release()
        else:
            # 锁被占用（正在打字），直接 kill 进程（不需要锁）
            if self._helper_process is not None:
                try:
                    self._helper_process.kill()
                except Exception:
                    pass
                # 标记为需要清理，下一次启动会检测到
                self._helper_process = None
                self._helper_ready = False

    def kill_helper(self):
        """公共方法：强制终止子进程（供外部调用）。"""
        self._kill_helper()

    # ====== 文字输入（进程隔离） ======

    def type_text(self, text, speed_min=50, speed_max=150, api_key=None, input_mode="wubi",
                 mixed_threshold=20, english_paste_threshold=50,
                 vision_model=None, vision_base_url=None):
        """通过子进程（Interception 驱动 + 五笔编码）输入文字。
        子进程崩溃不影响主进程。
        """
        return self._type_text_isolated(text, speed_min, speed_max, input_mode,
                                        mixed_threshold, english_paste_threshold,
                                        vision_model=vision_model, vision_base_url=vision_base_url)

    def _type_text_isolated(self, text, speed_min=50, speed_max=150, input_mode="wubi",
                            mixed_threshold=20, english_paste_threshold=50,
                            vision_model=None, vision_base_url=None):
        """通过子进程发送文字，崩溃安全。

        支持的 input_mode:
          - "wubi": 五笔逐字输入（默认）
          - "mixed": 智能混合（短用五笔/长用剪贴板，阈值由 mixed_threshold 控制）
          - "clipboard": 剪贴板粘贴（Interception 驱动级 Ctrl+V）

        使用空闲超时模式（心跳检测）：
          - 子进程每打几个字就发进度心跳
          - 只要子进程持续工作就不会超时
          - 只有超过 30 秒没有任何输出才判定为卡死
        """
        # 空闲超时：连续30秒没任何输出才算卡死（不是固定总时间）
        idle_timeout = 30

        # 根据 input_mode 选择 action 和参数
        if input_mode == "clipboard":
            cmd = {
                "action": "clipboard_paste",
                "text": text,
                "speed_min": speed_min,
                "speed_max": speed_max,
            }
        else:
            # 默认走五笔或混合模式
            cmd = {
                "action": "type_text",
                "text": text,
                "speed_min": speed_min,
                "speed_max": speed_max,
                "input_mode": input_mode,
                "mixed_threshold": mixed_threshold,
                "english_paste_threshold": english_paste_threshold,
            }

        result = self._send_to_helper(cmd, idle_timeout)

        if result is None:
            logger.error("子进程崩溃，输入失败")
            self._kill_helper()
            return False

        if result.get("status") == "ok":
            typed = result.get("typed", 0)
            failed = result.get("failed", 0)
            if failed > 0:
                logger.warning("子进程输入: %d 字成功, %d 字失败", typed, failed)
            return typed > 0
        else:
            logger.error("子进程输入失败: %s", result.get("message", ""))
            return False

    def _send_enter_isolated(self):
        """通过子进程发送回车。"""
        result = self._send_to_helper({"action": "press_enter"}, idle_timeout=5)

        if result is None:
            logger.error("子进程崩溃，回车发送失败")
            self._kill_helper()
            return False

        if result.get("status") == "ok":
            return True
        else:
            logger.error("子进程回车失败: %s", result.get("message", ""))
            return False

    # ====== 网页平台发送路径（鼠标 + 剪贴板右键粘贴 + 发送按钮） ======

    def _is_web_target(self):
        """当前激活平台是否为 Chromium 网页窗口。"""
        try:
            from config_manager import get_config
            c = get_config()
            platform = (c.get("platforms") or {}).get(c.get("active_platform", ""), {}) or {}
            cls = ((platform.get("window") or {}).get("class") or "")
            return cls.startswith("Chrome") or cls.startswith("Mozilla")
        except Exception:
            return False

    def _grab_region(self, rect):
        """截取屏幕区域并转灰度数组；失败返回 None。"""
        try:
            from PIL import ImageGrab
            import numpy as np
            img = ImageGrab.grab(bbox=tuple(int(v) for v in rect), all_screens=True)
            return np.asarray(img.convert("L"))
        except Exception as e:
            logger.warning("网页发送: 截图失败: %s", e)
            return None

    def _set_clipboard_text(self, text):
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception as e:
            logger.error("网页发送: 写入剪贴板失败: %s", e)
            return False

    def _right_click_at(self, x, y):
        try:
            u = ctypes.windll.user32
            u.SetCursorPos(int(x), int(y))
            time.sleep(0.12)
            u.mouse_event(0x0008, 0, 0, 0, 0)  # RIGHTDOWN
            time.sleep(0.05)
            u.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
            return True
        except Exception as e:
            logger.warning("网页发送: 右键失败: %s", e)
            return False

    def _send_message_web(self, text):
        """网页平台发送：点击输入框 → 右键粘贴 → 校验 → 点击发送按钮。"""
        try:
            from config_manager import get_config
            from rpa.input_verify import diff_ratio, send_button_point

            cfg = get_config()
            hwnd = self.wh.find_im_window()
            if not hwnd:
                logger.error("网页发送: 未找到目标窗口")
                return False
            rect = self.wh.get_input_box_rect(hwnd)
            if not rect:
                logger.error("网页发送: 无法获取输入框区域")
                return False

            ix = (rect[0] + rect[2]) // 2
            iy = (rect[1] + rect[3]) // 2
            if self._should_stop():
                return False
            self.click_at(ix, iy)
            time.sleep(0.35)
            empty = self._grab_region(rect)
            if not self._set_clipboard_text(text):
                return False

            verify = bool(cfg.get("web_send_verify", True))
            try:
                threshold = float(cfg.get("verify_diff_threshold", 0.01))
            except (TypeError, ValueError):
                threshold = 0.01
            threshold = min(0.5, max(0.001, threshold))
            try:
                retries = int(cfg.get("verify_retry", 1))
            except (TypeError, ValueError):
                retries = 1
            retries = max(0, min(3, retries))
            dx = int(cfg.get("web_paste_menu_dx", 39))
            dy = int(cfg.get("web_paste_menu_dy", -305))

            entered = False
            for attempt in range(retries + 1):
                if self._should_stop():
                    return False
                self._right_click_at(ix, iy)
                time.sleep(0.65)
                self.click_at(ix + dx, iy + dy)
                time.sleep(0.5)
                if not verify:
                    entered = True
                    break
                after = self._grab_region(rect)
                ratio = diff_ratio(empty, after)
                if ratio > threshold:
                    entered = True
                    break
                if ratio > threshold * 0.5:
                    logger.warning("网页发送: 粘贴结果不确定(diff=%.3f)，为避免重复不重试", ratio)
                    return False
                logger.warning("网页发送: 第 %d 次粘贴未生效(diff=%.3f)", attempt + 1, ratio)

            if not entered:
                logger.error("网页发送: 输入框未收到文本，取消发送（避免误发）")
                return False
            if self._should_stop():
                return False

            sx, sy = send_button_point(
                rect, int(cfg.get("web_send_button_offset", 44))
            )
            self.click_at(sx, sy)
            time.sleep(0.6)

            if verify:
                final = self._grab_region(rect)
                if diff_ratio(empty, final) > threshold:
                    logger.warning("网页发送: 发送后输入框仍有内容，可能未发送")
                    return False
            logger.info("网页发送成功: 右键粘贴 + 发送按钮")
            return True
        except Exception as e:
            logger.error("网页发送异常: %s", e, exc_info=True)
            return False

    # ====== 消息发送流程 ======

    def _should_stop(self):
        """检查是否应该停止"""
        if self._stop_check:
            return self._stop_check()
        return False

    def send_message(self, text, speed_min=50, speed_max=150, api_key=None, vision_model=None, vision_base_url=None, input_mode="wubi", mixed_threshold=20, english_paste_threshold=50):
        """
        完整的消息发送流程（进程隔离版）：
        1. 确保目标软件在前台
        2. 用视觉 AI 定位输入框并点击获取焦点
        3. 通过子进程（Interception + 五笔）逐字输入
        4. 通过子进程发送回车
        """
        # 开始前检查停止
        if self._should_stop():
            logger.info("收到停止信号，取消消息发送")
            return False

        # 确保在前台
        self.activate_im()
        time.sleep(random.uniform(0.2, 0.5))
        
        # 检查停止
        if self._should_stop():
            logger.info("收到停止信号，取消消息发送")
            return False

        # 用视觉 AI 定位输入框并点击获取焦点
        clicked = self._click_input_box_by_vision(api_key, vision_model, vision_base_url)
        if not clicked:
            # Fallback: 用固定像素矩形范围内随机点击
            logger.warning("视觉 AI 定位输入框失败，使用固定矩形范围随机点击")
            import random as _rnd
            input_rect = self.wh.get_input_box_rect()
            if input_rect:
                il, it, ir, ib = input_rect
                # 输入框边缘/内边距可能不聚焦，点击中心附近更稳
                fx = (il + ir) // 2 + _rnd.randint(-10, 10)
                fy = (it + ib) // 2 + _rnd.randint(-6, 6)
                logger.info("Fallback 输入框固定矩形点击: (%d,%d)", fx, fy)
                self.click_at(fx, fy)
                time.sleep(0.3)
            else:
                logger.warning("无法获取输入框矩形")
                return False

        # === 点击聊天框后立即检测并切换输入法 ===
        # 必须在点击聊天框之后、任何按键操作之前做，
        # 因为不同窗口的 IME 状态可能不同（比如浏览器是英文模式，微信是中文模式）。
        if input_mode != "clipboard":
            self._ensure_ime_mode(text)

        # 先清空输入框（防止之前残留的文字）
        self._clear_input_box()
        time.sleep(0.15)

        # 检查停止
        if self._should_stop():
            logger.info("收到停止信号，取消消息发送")
            return False

        # 输入文字（子进程隔离）
        logger.info("开始输入消息 (%d 字)", len(text))
        start = time.time()

        # 缓存 api_key 给子进程使用
        self._last_api_key = api_key
        input_success = self.type_text(text, speed_min, speed_max,
                                       api_key=api_key, input_mode=input_mode,
                                       mixed_threshold=mixed_threshold,
                                       english_paste_threshold=english_paste_threshold,
                                       vision_model=vision_model,
                                       vision_base_url=vision_base_url)

        elapsed = (time.time() - start) * 1000
        if input_success:
            logger.info("输入完成，耗时 %.0fms", elapsed)
        else:
            logger.error("输入失败！耗时 %.0fms", elapsed)

        # 检查停止
        if self._should_stop():
            logger.info("收到停止信号，不发送回车")
            return False

        # 等待一下再发送（像真人一样有个短暂停顿）
        time.sleep(random.uniform(0.3, 0.6))

        # 按回车发送（子进程隔离）
        self._send_enter_isolated()
        time.sleep(random.uniform(0.2, 0.6))

        logger.info("消息发送流程完成")
        return input_success

    def _clear_input_box(self):
        """清空输入框（通过子进程发送 Ctrl+A 全选 + Backspace）。"""
        try:
            result = self._send_to_helper({"action": "clear_input"}, idle_timeout=5)
            if result and result.get("status") == "ok":
                return
            logger.error("清空输入框失败: %s", result.get("message", "") if result else "子进程无响应")
        except Exception as e:
            logger.error("清空输入框异常: %s", e)

    def _get_ime_hwnd(self):
        wechat_hwnd = self.wh.find_im_window()
        if not wechat_hwnd:
            return None
        imm32 = ctypes.WinDLL('imm32')
        ime_hwnd = imm32.ImmGetDefaultIMEWnd(wechat_hwnd)
        return ime_hwnd

    def _ensure_ime_mode(self, text):
        """确保输入法处于正确的中文/英文模式。

        WindInput RPC 模式：通过 System.GetStatus.chinese_mode 检测，100% 准确。
        fallback 模式：使用 IMM32 API 检测微软五笔。
        """
        import re as _re
        need_chinese = bool(_re.search(r'[一-鿿　-〿＀-￯]', text))

        # 优先用 WindInput RPC 检测
        try:
            try:
                from windinput_rpc import WindInputRPC
            except ImportError:
                from rpa.windinput_rpc import WindInputRPC
            rpc = WindInputRPC()
            if rpc.connect():
                status = rpc.get_status()
                rpc.disconnect()
                if status:
                    current_is_chinese = status.get("chinese_mode", True)
                    if current_is_chinese == need_chinese:
                        logger.info("[IME] WindInput 状态正确: %s，无需切换",
                                    "中文" if current_is_chinese else "英文")
                        return
                    logger.info("[IME] WindInput 需切换: %s → %s",
                                "中文" if current_is_chinese else "英文",
                                "中文" if need_chinese else "英文")
                    self._send_to_helper({"action": "toggle_ime"}, idle_timeout=5)
                    return
        except Exception as e:
            logger.debug("[IME] WindInput RPC 检测失败: %s，fallback IMM32", e)

        # fallback: IMM32 API 检测
        try:
            ime_hwnd = self._get_ime_hwnd()
            if not ime_hwnd:
                logger.warning("[IME] 无法获取 IME 窗口句柄，跳过检测")
                return
            user32 = ctypes.WinDLL('user32')
            WM_IME_CONTROL = 0x0283
            IMC_GETCONVERSIONMODE = 0x0001
            conv_mode = user32.SendMessageW(ime_hwnd, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0)
            current_is_chinese = bool(conv_mode & 0x0001)
            if current_is_chinese == need_chinese:
                logger.info("[IME] 状态正确: %s，无需切换 (conv=%#010x)", "中文" if current_is_chinese else "英文", conv_mode)
                return
            logger.info("[IME] 需切换: %s → %s (conv=%#010x)", "中文" if current_is_chinese else "英文", "中文" if need_chinese else "英文", conv_mode)
            self._send_to_helper({"action": "toggle_ime"}, idle_timeout=5)
        except Exception as e:
            logger.warning("[IME] 检测异常: %s", e)

    def activate_im(self):
        """激活目标窗口到前台（仅在窗口未在前台时才操作，避免重复闪烁）"""
        # ★ 检查窗口是否已在前台且非最小化，避免不必要的窗口操作导致闪烁
        try:
            hwnd = self.wh.find_im_window()
            if hwnd:
                fg = self.wh.user32.GetForegroundWindow()
                _p = self.wh  # 引用 WindowHelper 实例
                from utils.window_helper import WINDOWPLACEMENT, SW_SHOWMINIMIZED
                wp = WINDOWPLACEMENT()
                wp.length = ctypes.sizeof(WINDOWPLACEMENT)
                self.wh.user32.GetWindowPlacement(hwnd, ctypes.byref(wp))
                is_minimized = wp.showCmd == SW_SHOWMINIMIZED
                if fg == hwnd and not is_minimized:
                    return True  # 已在前台，跳过
        except Exception:
            pass
        return self.wh.bring_to_front()

    def scroll_at(self, screen_x, screen_y, direction="down", times=8):
        """在屏幕指定位置滚动鼠标滚轮（不点击）。"""
        x, y = int(screen_x), int(screen_y)
        try:
            result = self._send_to_helper({
                "action": "mouse_scroll",
                "x": x, "y": y,
                "direction": direction,
                "times": max(1, int(times)),
            }, idle_timeout=10)
            if result and result.get("status") == "ok":
                logger.info("鼠标滚动成功 (%d,%d) %s x%d", x, y, direction, times)
                return True
            err_msg = result.get("message", "") if result else "子进程无响应"
            logger.error("鼠标滚动失败 (%d,%d): %s", x, y, err_msg)
        except Exception as e:
            logger.error("鼠标滚动异常 (%d,%d): %s", x, y, e)
        return False

    def click_at(self, screen_x, screen_y, delay=0.1, move=True):
        """在屏幕指定坐标执行鼠标左键点击。

        Args:
            screen_x: 屏幕X坐标
            screen_y: 屏幕Y坐标
            delay: 点击前延迟（秒）
            move: 是否先移动鼠标到目标位置（双击时第二次设为False跳过贝塞尔移动）
        """
        x, y = int(screen_x), int(screen_y)

        # 通过 Interception 子进程发送鼠标操作
        if move:
            action = "mouse_move_click"  # 贝塞尔曲线移动 + 点击
        else:
            action = "mouse_click"  # 直接点击（不移动）

        try:
            result = self._send_to_helper({"action": action, "x": x, "y": y, "delay": delay}, idle_timeout=10)
            if result and result.get("status") == "ok":
                method = result.get("method", "unknown")
                logger.info("鼠标点击成功 (%d,%d) [%s]", x, y, method)
                return True
            err_msg = result.get("message", "") if result else "子进程无响应"
            logger.error("Interception 鼠标点击失败 (%d,%d): %s", x, y, err_msg)
        except Exception as e:
            logger.error("Interception 鼠标点击异常 (%d,%d): %s", x, y, e)
        return False

    def double_click_at(self, screen_x, screen_y, delay=0.1):
        """在屏幕指定坐标执行双击（已改为单击，避免弹出小窗口）"""
        self.click_at(screen_x, screen_y, delay)
        time.sleep(0.5)
        # 不再执行第二次点击，新版双击联系人列表项会弹出独立小窗口

    def click_message_icon(self, hwnd=None, api_key=None):
        """点击左侧图标栏的「消息」图标"""
        hwnd = hwnd or self.wh.find_im_window()
        if not hwnd:
            return False

        render = self.wh.get_render_hwnd()
        if render:
            rect = self.wh.get_window_rect(render)
        else:
            rect = self.wh.get_window_rect(hwnd)

        if not rect:
            return False

        left, top, right, bottom = rect
        win_w = right - left
        win_h = bottom - top

        icon_x = left + int(win_w * 0.05)
        icon_y = top + int(win_h * 0.08)

        use_template = False
        try:
            import cv2
            import numpy as np
            from PIL import ImageGrab
            import os

            snap_width = 80
            icon_rect = (left, top, left + snap_width, bottom)
            pil_img = ImageGrab.grab(bbox=icon_rect)
            icon_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

            template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'config', 'message_icon_template.png')

            if os.path.exists(template_path):
                template = cv2.imread(template_path)
                if template is not None:
                    result = cv2.matchTemplate(icon_img, template, cv2.TM_CCOEFF_NORMED)
                    min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

                    logger.info("模板匹配结果: 相似度=%.3f, 位置=(%d,%d), 截图宽=%dpx",
                                max_val, max_loc[0], max_loc[1], icon_img.shape[1])

                    if max_val >= 0.6:
                        template_h, template_w = template.shape[:2]
                        icon_x = left + max_loc[0] + template_w // 2
                        icon_y = top + max_loc[1] + template_h // 2
                        use_template = True
                        logger.info("模板匹配定位成功: 截图内(%d,%d) → 屏幕(%d,%d)",
                                    max_loc[0] + template_w // 2, max_loc[1] + template_h // 2, icon_x, icon_y)
                    else:
                        logger.warning("模板匹配相似度太低 (%.3f < 0.6)，用 fallback 比例坐标", max_val)
                else:
                    logger.warning("无法加载模板图片，用 fallback 比例坐标")
            else:
                logger.warning("模板图片不存在: %s，用 fallback 比例坐标", template_path)
        except Exception as e:
            logger.error("模板匹配异常: %s", e, exc_info=True)

        self.double_click_at(icon_x, icon_y)
        logger.info("双击了消息图标 (x=%d, y=%d)", icon_x, icon_y)
        return True

    def _click_input_box_by_vision(self, api_key, vision_model=None, vision_base_url=None):
        """点击输入框获取焦点（优先用固定矩形范围随机点击）"""
        try:
            import random as _rnd
            input_rect = self.wh.get_input_box_rect()
            if input_rect:
                il, it, ir, ib = input_rect
                # 输入框边缘/内边距可能不聚焦，点击中心附近更稳
                fx = (il + ir) // 2 + _rnd.randint(-10, 10)
                fy = (it + ib) // 2 + _rnd.randint(-6, 6)
                logger.info("使用输入框中心点击: (%d,%d)", fx, fy)
                ok = self.click_at(fx, fy)
                time.sleep(0.3)
                return ok is not False

            # Fallback: 用视觉 AI 单独定位（截取底部区域）
            if not api_key:
                return False

            import cv2
            import numpy as np
            from PIL import ImageGrab

            hwnd = self.wh.find_im_window()
            if not hwnd:
                return False

            win_rect = self.wh.get_window_rect(hwnd)
            if not win_rect:
                return False

            left, top, right, bottom = win_rect
            win_h = bottom - top

            snap_top = top + int(win_h * 0.65)
            snap_rect = (left, snap_top, right, bottom)
            pil_img = ImageGrab.grab(bbox=snap_rect)
            bottom_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

            python_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if python_root not in sys.path:
                sys.path.insert(0, python_root)
            from ai.vision_analyzer import find_input_box_position

            pos = find_input_box_position(api_key, bottom_img, model=vision_model, base_url=vision_base_url)
            if not pos:
                logger.warning("视觉 AI 未能定位输入框")
                return False

            screen_x = left + pos["x"]
            screen_y = snap_top + pos["y"]

            # 视觉AI定位到中心点后，用固定矩形范围随机点击
            input_rect2 = self.wh.get_input_box_rect()
            if input_rect2:
                il2, it2, ir2, ib2 = input_rect2
                fx = _rnd.randint(il2 + 5, ir2 - 5)
                fy = _rnd.randint(it2 + 5, ib2 - 5)
            else:
                fx = screen_x + _rnd.randint(-30, 30)
                fy = screen_y + _rnd.randint(-5, 5)

            logger.info("视觉 AI 定位输入框: 截图内(%d,%d) -> 屏幕(%d,%d)",
                        pos["x"], pos["y"], fx, fy)

            self.click_at(fx, fy)
            time.sleep(0.3)
            return True

        except ImportError as e:
            logger.warning("无法导入视觉 AI 模块: %s", e)
            return False
        except Exception as e:
            logger.error("视觉 AI 定位输入框异常: %s", e, exc_info=True)
            return False

    # ====== 获取联系人联系号 ======

    def click_contact_menu_button(self, hwnd=None):
        """点击聊天窗口右上角的「三个点」菜单按钮

        三个点位于聊天区域标题栏右侧，在目标窗口的 chat_area 右上角区域。
        使用 window_helper 的窗口矩形来定位。
        """
        rect = self.wh.get_window_rect(hwnd)
        if not rect:
            return False

        left, top, right, bottom = rect

        # 三个点按钮位置：聊天标题栏右侧
        # chat_area 左边界在 left+236，三个点在右上角偏左
        menu_x = right - 42
        menu_y = top + 15

        logger.info("点击右上角三个点: (%d, %d)", menu_x, menu_y)
        self.click_at(menu_x, menu_y)
        time.sleep(0.8)
        return True

    def click_contact_avatar_in_profile(self, hwnd=None):
        """在弹出的个人资料面板中点击头像

        点击后弹出更详细的个人资料页面（包含联系号）。
        头像位于弹窗的左上角区域。
        """
        rect = self.wh.get_window_rect(hwnd)
        if not rect:
            return False

        left, top, right, bottom = rect
        win_w = right - left
        win_h = bottom - top

        # 弹出的个人资料面板通常偏左偏中，头像大约在窗口左1/3、上1/3处
        avatar_x = left + int(win_w * 0.25)
        avatar_y = top + int(win_h * 0.25)

        logger.info("点击个人资料头像: (%d, %d)", avatar_x, avatar_y)
        self.click_at(avatar_x, avatar_y)
        time.sleep(1.0)
        return True

    def press_escape(self):
        """按 Esc 键关闭弹窗"""
        result = self._send_to_helper({"action": "press_key", "key": "escape"}, idle_timeout=5)
        if result and result.get("status") == "ok":
            logger.debug("Esc 键已发送")
            return True
        logger.error("Esc 键发送失败")
        return False

    def press_win(self):
        """按 Windows 键（打开开始菜单，用于安全关闭弹窗）"""
        result = self._send_to_helper({"action": "press_key", "key": "lwin"}, idle_timeout=5)
        if result and result.get("status") == "ok":
            logger.debug("Windows 键已发送")
            time.sleep(0.3)  # 等待开始菜单弹出
            # 再按一次 Windows 键关掉开始菜单
            self._send_to_helper({"action": "press_key", "key": "lwin"}, idle_timeout=5)
            time.sleep(0.2)
            return True
        logger.error("Windows 键发送失败")
        return False

    def close_popup_safe(self):
        """安全关闭弹窗：按 Win 键打开开始菜单 → 弹窗消失 → 再按 Win 关掉开始菜单"""
        return self.press_win()
