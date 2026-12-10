# -*- coding: utf-8 -*-
"""
进程隔离的按键发送器。

核心设计：
  把所有键盘发送操作（Interception 驱动 + 五笔编码）放到一个独立子进程里执行。
  即使 Interception 驱动导致子进程崩溃（Access Violation 0xC0000005），
  主 Python 进程（FastAPI / uvicorn）完全不受影响。

输入方式：Interception 键盘驱动 + WindInput RPC 编码查询
  - 使用 interception-python 库的 key_down/key_up 发送按键
  - 通过 WindInput (Lin渊五笔) RPC 接口查询五笔86编码（优先）
  - 系统微软五笔词库 (ChsWubiNew.lex) 作为后台异步兜底
  - 系统词库解析在独立线程完成，不阻塞主流程启动

通信方式：
  主进程通过 stdin 把"指令"发给子进程，
  子进程执行后通过 stdout 回报状态。

用法：
  python type_helper.py  (stdin→stdout JSON 协议)

协议：
  主进程写入 stdin: {"action": "type_text", "text": "你好", "speed_min": 50, "speed_max": 150}
  或:                   {"action": "press_enter"}
  或:                   {"action": "clear_input"}
  子进程返回 stdout:    {"status": "ok", "typed": 2, "failed": 0}
  或:                   {"status": "error", "message": "..."}
"""

import json
import logging
import os
import random
import sys
import time
import ctypes
import base64
import hashlib
import struct
import io
import threading
from collections import OrderedDict

# 子进程的 stdout/stderr 统一按 UTF-8 输出，避免父进程日志里出现 U+FFFD 乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ====== Windows DPI 感知（必须在读取屏幕尺寸/换算鼠标坐标之前）======
# 主后端现在按物理像素传坐标；子进程若仍为 DPI unaware，
# GetSystemMetrics 会返回逻辑尺寸，Interception 绝对坐标换算会整体偏移。
if sys.platform == 'win32':
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# 配置日志到 stderr（不污染 stdout 通信通道）
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [type_helper] %(levelname)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("type_helper")


# ====== Interception 驱动（使用 interception-python 库） ======

_driver_ok = False
_mouse_ok = False
try:
    from interception import key_down, key_up
    from interception._keycodes import get_key_information
    # 尝试调用一次来验证驱动是否正常
    get_key_information('a')
    _driver_ok = True
    logger.info("Interception 键盘驱动加载成功")
except Exception as e:
    _driver_ok = False
    logger.error("Interception 键盘驱动加载失败: %s", e)

try:
    import interception as _ic_module
    _ic_module.auto_capture_devices(keyboard=False, mouse=True)
    _mouse_ok = True
    logger.info("Interception 鼠标驱动加载成功")
except Exception as e:
    _mouse_ok = False
    logger.error("Interception 鼠标驱动加载失败: %s", e)

# 贝塞尔曲线参数（模拟真人鼠标移动轨迹）
_bezier_params = None
try:
    from interception import beziercurve
    _bezier_params = beziercurve.BezierCurveParams(target_points=180)
    logger.info("贝塞尔曲线鼠标轨迹已启用")
except Exception as e:
    logger.warning("贝塞尔曲线模块不可用，鼠标将直接移动: %s", e)

# 鼠标加速控制（Windows 系统 API）
import contextlib

@contextlib.contextmanager
def _disable_mouse_acceleration():
    """临时禁用 Windows 鼠标指针加速，移动完成后自动恢复。
    move_relative 受鼠标加速影响：180步累积偏差可达数百像素（距离越远偏差越大）。
    禁用后 move_relative 的实际移动距离 = 预期距离，不再冲过头。
    """
    SPI_GETMOUSE = 3
    SPI_SETMOUSE = 4
    SPIF_SENDCHANGE = 2
    params = (ctypes.c_int * 3)(0, 0, 0)
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETMOUSE, 0, params, 0)
    old = (params[0], params[1], params[2])
    no_accel = (ctypes.c_int * 3)(0, 0, 0)
    ctypes.windll.user32.SystemParametersInfoW(SPI_SETMOUSE, 0, no_accel, SPIF_SENDCHANGE)
    try:
        yield
    finally:
        restore = (ctypes.c_int * 3)(old[0], old[1], old[2])
        ctypes.windll.user32.SystemParametersInfoW(SPI_SETMOUSE, 0, restore, SPIF_SENDCHANGE)


# ====== 五笔编码查询（WindInput RPC + 系统词库后台兜底） ======
# 通过 WindInput (Lin渊五笔) 的命名管道 RPC 接口查询五笔编码
# 优势：100% 准确、码表直接从输入法同步
#
# 核心设计：
#   启动时从 WindInput RPC 拉取 wubi86 方案的全量码表（约2万字，0.1秒完成）
#   存为内存字典，后续查编码直接查内存，不再逐次调 RPC
#   这样确保软件码表和输入法码表始终一致——输入法有什么我们就用什么
#
#   系统微软五笔词库 (ChsWubiNew.lex) 在后台异步解析（约2.7秒），
#   解析完成后悄悄合并到码表，不阻塞主流程运行：
#   - RPC 成功时：系统词库只补充 RPC 范围外的词组
#   - RPC 失败时：系统词库作为主码表

_windinput_rpc = None  # WindInput RPC 客户端实例
_wubi_table = None      # 码表: {字/词: 最简编码}，来源：WindInput RPC 或系统五笔词库
_WUBI_SCHEMA = "wubi86" # 锁定使用 wubi86 方案（极点五笔）
_wubi_source = "none"   # 码表来源标记: "windinput" / "system_lex" / "none"
_lex_bg_thread = None   # 后台系统词库解析线程
_lex_bg_done = threading.Event()  # 后台解析完成事件
_candidate_cache = {}    # 候选位置缓存: {(字, 编码): 候选位index}，避免重复 RPC
_lookup_ok = None       # LookupCandidates 是否可用（None=未检测, True/False）
_ime_switched_to_wind = False  # 是否已切换到Lin渊五笔

# 系统微软五笔词库路径
_MS_WUBI_LEX_PATHS = [
    r'C:\Windows\InputMethod\CHS\ChsWubiNew.lex',
    r'C:\Windows\InputMethod\CHS\ChsWubi.lex',
]

# 抽样校验用的已知编码（极点五笔 wubi86）
_VERIFY_SAMPLES = {
    "工": "a", "我": "q", "大": "dd", "太": "dy",
    "看": "rhf", "你好": "wqvb", "中国": "khlg",
}

def _load_wubi():
    """初始化五笔码表：WindInput RPC 优先，系统词库后台异步兜底

    启动流程（非阻塞）：
    1. 尝试连接 WindInput RPC → 成功则同步码表，软件立即可用
    2. RPC 连接失败 → 启动后台线程解析系统 ChsWubiNew.lex（约2.7秒）
       同时先用空码表让软件启动，解析完成后悄悄替换
    3. RPC 成功 → 同样启动后台线程解析系统词库作为补充缓存
       后台解析完成后合并到码表（只补充 RPC 同步范围外的词组）
    """
    global _windinput_rpc, _wubi_table, _wubi_source

    if _wubi_table is not None:
        return True

    rpc_ok = False
    try:
        # 兼容打包环境和开发环境的 import
        try:
            from windinput_rpc import WindInputRPC
        except ImportError:
            from rpa.windinput_rpc import WindInputRPC
        _windinput_rpc = WindInputRPC()
        if not _windinput_rpc.connect():
            logger.warning("WindInput RPC 连接失败，将使用系统词库兜底")
            _windinput_rpc = None
        else:
            # 强制切换到 wubi86 方案
            status = _windinput_rpc.get_status()
            if status and status.get("schema_id") != _WUBI_SCHEMA:
                _windinput_rpc.set_active_schema(_WUBI_SCHEMA)
                time.sleep(0.5)  # 等待方案切换生效
                logger.info("WindInput 方案已从 %s 切换到 %s", status.get("schema_id"), _WUBI_SCHEMA)

            # 抽样校验：确认当前方案确实是 wubi86（极点五笔）
            if not _verify_schema():
                logger.error("WindInput 码表校验失败！RPC 返回的编码和 wubi86 不一致")
                logger.error("可能是方案切换未生效或 WindInput 版本不兼容")

            # 从 WindInput 全量拉取码表（约0.1秒，很快）
            _wubi_table = _sync_wubi_table_from_rpc()
            if _wubi_table and len(_wubi_table) > 1000:
                _wubi_source = "windinput"
                rpc_ok = True
                logger.info("WindInput RPC 连接成功, 方案=%s, 已同步码表 %d 字",
                            _WUBI_SCHEMA, len(_wubi_table))
            else:
                logger.warning("WindInput 同步码表异常 (%d字), 将使用系统词库兜底",
                               len(_wubi_table) if _wubi_table else 0)
                _wubi_table = None
                _windinput_rpc = None

    except Exception as e:
        logger.error("WindInput RPC 初始化失败: %s, 将使用系统词库兜底", e)
        _windinput_rpc = None

    # 无论 RPC 是否成功，都启动后台线程解析系统词库
    # - RPC 成功：系统词库作为补充缓存（合并 RPC 范围外的词组）
    # - RPC 失败：系统词库作为主码表（解析完成后替换空表）
    _start_lex_bg_loader()
    logger.info("系统五笔词库后台解析线程已启动，不阻塞主流程")

    return rpc_ok or _wubi_table is not None


def _start_lex_bg_loader():
    """启动后台线程解析系统微软五笔词库，解析完成后悄悄合并到码表

    线程安全：
    - 解析在独立线程中完成，不阻塞主流程
    - 解析完成后用 _merge_lex_table() 合并，合并操作只新增不覆盖
    - 合并期间加锁，保证码表查询不受影响
    """
    global _lex_bg_thread

    def _bg_worker():
        global _wubi_table, _wubi_source
        try:
            for lex_path in _MS_WUBI_LEX_PATHS:
                if not os.path.isfile(lex_path):
                    continue
                try:
                    table = _parse_ms_wubi_lex(lex_path)
                    if table and len(table) > 1000:
                        _merge_lex_table(table)
                        logger.info("系统五笔词库后台解析完成: %s, %d 字/词组已合并",
                                    lex_path, len(table))
                        break
                    else:
                        logger.warning("系统五笔词库后台解析结果异常 (%d条): %s",
                                       len(table) if table else 0, lex_path)
                except Exception as e:
                    logger.warning("系统五笔词库后台解析失败: %s, %s", lex_path, e)

            # 如果 RPC 也没成功，且后台解析也没拿到数据
            if _wubi_table is None or len(_wubi_table) == 0:
                logger.error("系统五笔词库不可用，五笔输入功能可能受限")
                logger.error("请安装 WindInput (Lin渊五笔) 或确保系统五笔输入法已启用")

        except Exception as e:
            logger.error("系统五笔词库后台线程异常: %s", e)
        finally:
            _lex_bg_done.set()

    _lex_bg_thread = threading.Thread(target=_bg_worker, name="wubi-lex-bg", daemon=True)
    _lex_bg_thread.start()


_table_lock = threading.Lock()

def _merge_lex_table(lex_table):
    """将系统词库解析结果合并到内存码表（线程安全）

    合并策略：
    - 已有编码的字/词组（来自 WindInput RPC）：不覆盖，RPC 码表优先
    - 没有编码的字/词组：补充进来（扩展覆盖面）
    - 如果当前码表为空（RPC 连接失败）：整个 lex 表作为主码表
    """
    global _wubi_table, _wubi_source

    with _table_lock:
        if _wubi_table is None or len(_wubi_table) == 0:
            # RPC 失败，lex 表作为主码表
            _wubi_table = lex_table
            _wubi_source = "system_lex"
            logger.info("系统词库已设为主码表: %d 字/词组", len(lex_table))
        else:
            # RPC 成功，lex 表作为补充（只新增，不覆盖 RPC 编码）
            added = 0
            for key, code in lex_table.items():
                if key not in _wubi_table:
                    _wubi_table[key] = code
                    added += 1
            if added > 0:
                logger.info("系统词库补充了 %d 个额外词组到 RPC 码表", added)


def _parse_ms_wubi_lex(lex_path):
    """解析微软五笔 .lex 词库文件，返回 {字/词: 最简编码} 字典

    文件格式 (imscwubi)：
    - 头部 0x40 字节：magic + 版本 + 偏移
    - 索引 0x40~0xA8：26 个 uint32，每个字母桶在 table_data 中的偏移
    - 数据 0xA8~末尾：按字母分桶的编码-文字对

    每条记录：
    - uint16 length (整条记录字节数)
    - uint16 weight (权重，值越大排越前)
    - uint16 code_length (编码字符数)
    - char16 code[4] (编码，UTF-16LE，固定8字节)
    - char16 text[] (文字，UTF-16LE)
    - uint16 0x0000 (结束标记)
    """
    with open(lex_path, 'rb') as f:
        data = f.read()

    # 校验 magic
    if data[:8] != b'imscwubi':
        logger.warning("不是有效的微软五笔词库: %s", lex_path)
        return None

    index_offset = struct.unpack_from('<I', data, 0x0C)[0]  # 0x40
    table_offset = struct.unpack_from('<I', data, 0x10)[0]  # 0xA8

    # 26 个字母桶偏移
    alpha_offsets = []
    for i in range(26):
        off = struct.unpack_from('<I', data, index_offset + i * 4)[0]
        alpha_offsets.append(off)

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

            # 编码 (UTF-16LE)
            code_chars = []
            for j in range(min(code_length, 4)):
                ch = struct.unpack_from('<H', data, off + 6 + j * 2)[0]
                code_chars.append(chr(ch))
            code = ''.join(code_chars)

            # 文字 (UTF-16LE)
            text_start = off + 6 + 8  # code 固定 8 字节
            text_end = off + length
            text_bytes = data[text_start:text_end]
            if len(text_bytes) >= 2 and text_bytes[-2:] == b'\x00\x00':
                text_bytes = text_bytes[:-2]
            if not text_bytes:
                off += length
                continue
            text = text_bytes.decode('utf-16-le', errors='replace')

            if text:
                # 同一字保留最短编码（最简码优先）
                if text not in table or len(code) < len(table[text]):
                    table[text] = code

            off += length

    return table


def _verify_schema():
    """抽样校验 WindInput 当前方案的编码是否和 wubi86（极点五笔）一致"""
    if _windinput_rpc is None:
        return False
    try:
        # 用几个已知编码的字做校验
        verify_words = list(_VERIFY_SAMPLES.keys())
        result = _windinput_rpc.batch_encode(verify_words, _WUBI_SCHEMA)
        if not result:
            logger.warning("抽样校验: RPC 返回空结果")
            return False

        mismatch = 0
        for word, expected_code in _VERIFY_SAMPLES.items():
            actual_code = result.get(word, "")
            if actual_code != expected_code:
                mismatch += 1
                logger.warning("抽样校验不一致: %s → 实际=%s, 期望=%s", word, actual_code, expected_code)

        if mismatch == 0:
            logger.info("抽样校验通过: %d/%d 全部一致", len(_VERIFY_SAMPLES), len(_VERIFY_SAMPLES))
            return True
        else:
            logger.warning("抽样校验: %d/%d 不一致", mismatch, len(_VERIFY_SAMPLES))
            return mismatch < len(_VERIFY_SAMPLES) // 2  # 允许少量偏差（词组可能不同）
    except Exception as e:
        logger.warning("抽样校验异常: %s", e)
        return False


def _sync_wubi_table_from_rpc():
    """从 WindInput RPC 全量拉取 wubi86 码表，返回 {字: 编码} 字典

    拉取范围：CJK 基本区 U+4E00~U+9FFF（20992字）
    性能：20992字一次性 BatchEncode 约 0.1 秒
    """
    if _windinput_rpc is None:
        return None
    try:
        import time as _t
        start = _t.time()

        # CJK 基本区全部汉字
        all_chars = [chr(0x4E00 + i) for i in range(20992)]

        # 分批查询（每批5000字，避免管道消息过大）
        table = {}
        batch_size = 5000
        for i in range(0, len(all_chars), batch_size):
            batch = all_chars[i:i + batch_size]
            result = _windinput_rpc.batch_encode(batch, _WUBI_SCHEMA)
            if result:
                table.update(result)
            else:
                logger.warning("批量查询第 %d 批返回空", i // batch_size)

        elapsed = _t.time() - start
        logger.info("从 WindInput 同步码表完成: %d 字, 耗时 %.2f 秒", len(table), elapsed)
        return table

    except Exception as e:
        logger.error("从 WindInput 同步码表失败: %s", e)
        return None


def get_wubi_code(char):
    """获取汉字的五笔编码

    全部从 WindInput 输入法同步的码表查询，和输入法 100% 一致。
    罕见字如果在同步范围外，通过 RPC 实时补查。
    """
    # 1. 优先用从 WindInput 同步的内存码表
    if _wubi_table is not None:
        code = _wubi_table.get(char, '')
        if code:
            return code

    # 2. RPC 实时查询（同步范围外的罕见字/词组）
    if _windinput_rpc is not None:
        try:
            code = _windinput_rpc.get_wubi_code(char, _WUBI_SCHEMA)
            if code:
                return code
        except Exception as e:
            logger.warning("RPC 查询编码失败: %s", e)

    return ''


def _batch_get_wubi_codes(words):
    """批量查询五笔编码

    优先从内存码表查（和输入法同步的），缺失的再 RPC 补查
    """
    result = {}
    missing = []

    # 先从内存码表查
    if _wubi_table is not None:
        for w in words:
            code = _wubi_table.get(w, '')
            if code:
                result[w] = code
            else:
                missing.append(w)
    else:
        missing = list(words)

    # 缺失的用 RPC 补查
    if missing and _windinput_rpc is not None:
        try:
            rpc_result = _windinput_rpc.batch_encode(missing, _WUBI_SCHEMA)
            if rpc_result:
                result.update(rpc_result)
        except Exception as e:
            logger.warning("RPC 批量查询失败: %s", e)

    return result


def get_candidate_index(target, code):
    """获取目标字在候选列表中的索引位置（0-based）。

    通过自定义 WindInput 的 Dict.LookupCandidates RPC 接口查询精确候选位置。
    使用 SortByNatural 排序（码表原始权重，不受用户词频影响）。

    返回值:
      0 = 第1位候选（按空格选中）
      1 = 第2位候选（按数字2选中）
      -1 = 查询失败或未找到目标字

    缓存机制：
      查询结果会缓存到 _candidate_cache，同一字+编码组合不重复查询。
      对于五笔重码字（3317个编码），首次查询后缓存命中率 100%。
    """
    global _lookup_ok

    # 1. 查缓存
    cache_key = (target, code)
    if cache_key in _candidate_cache:
        return _candidate_cache[cache_key]

    # 2. 如果 LookupCandidates 之前检测过不可用，直接返回 0
    if _lookup_ok is False:
        return 0

    # 3. 通过 RPC 查询候选列表
    if _windinput_rpc is not None:
        try:
            result = _windinput_rpc.lookup_candidates(code, _WUBI_SCHEMA, limit=20)
            if result and result.get("candidates"):
                # 标记 LookupCandidates 可用
                _lookup_ok = True

                # 在候选列表中找到目标字
                for c in result["candidates"]:
                    if c["text"] == target:
                        idx = c["index"]
                        _candidate_cache[cache_key] = idx
                        return idx

                # 目标字不在候选列表中（可能编码不对或字太生僻）
                # 缓存 -1 但返回 0 作为 fallback（按空格试试）
                _candidate_cache[cache_key] = -1
                logger.warning("候选列表中未找到目标字: %s (编码=%s, 候选数=%d)",
                                repr(target), code, len(result["candidates"]))
                return 0

            # RPC 返回空结果 — 可能是自定义版没装，或者是原版 WindInput
            if _lookup_ok is None:
                # 首次查询失败，标记 LookupCandidates 不可用
                _lookup_ok = False
                logger.info("Dict.LookupCandidates 不可用（原版 WindInput?），候选位置回退为 0")

        except Exception as e:
            logger.warning("LookupCandidates RPC 调用失败: %s", e)
            if _lookup_ok is None:
                _lookup_ok = False

    # 4. fallback: 无 RPC 或查询失败，返回 0（按空格）
    return 0


def _compute_phrase_code(phrase):
    """按五笔86规则计算词组编码。

    全部从 WindInput 输入法同步的码表查询，100% 准确。
    同步码表包含词组编码，单字和词组都能直接查到。
    """
    if not phrase:
        return ''

    n = len(phrase)

    # 单字：直接返回简码
    if n == 1:
        return get_wubi_code(phrase)

    # 从内存码表查词组编码
    if _wubi_table is not None:
        code = _wubi_table.get(phrase, '')
        if code:
            return code

    # RPC 实时查词组编码
    if _windinput_rpc is not None:
        try:
            code = _windinput_rpc.get_wubi_code(phrase, _WUBI_SCHEMA)
            if code:
                return code
        except Exception:
            pass

    return ''


def _segment_to_units(text):
    """贪心最长匹配分词：将中文文本拆成词组+单字的序列。

    策略：从左到右，每次尽量匹配最长的词组，
    匹配不上则退回单字。词组验证条件：
    按五笔规则能算出编码（从 WindInput 同步的码表查询）。

    非中文字符（标点等）不参与分词，逐个保留。
    """
    if _wubi_table is None:
        # 无码表时退回逐字
        return list(text)

    units = []
    i = 0
    max_phrase_len = 7  # 五笔词组最长一般7字

    while i < len(text):
        ch = text[i]

        # 非中文字符直接保留
        if not ('\u4e00' <= ch <= '\u9fff'):
            units.append(ch)
            i += 1
            continue

        # 贪心：从最长开始试
        matched = None
        for length in range(min(max_phrase_len, len(text) - i), 1, -1):
            phrase = text[i:i + length]
            code = _compute_phrase_code(phrase)
            if code:
                matched = phrase
                break

        if matched:
            units.append(matched)
            i += len(matched)
        else:
            # 单字 fallback
            units.append(ch)
            i += 1

    return units











# ====== 中文标点映射 ======

# 不需要 Shift 的中文标点 → 英文键名
DIRECT_PUNCT = {
    '，': ',',
    '。': '.',
    '；': ';',
    '、': '/',
}

# 所有需要 Shift 的中文标点 → 统一用手动 Shift 方式
# 映射：中文标点 → 底层键名（必须是 shift=False 的键名，避免 _ic_send_key 内部再发 Shift）
# 手动 Shift 保持 60ms+ 按下时间，让微软五笔识别为修饰键而非"单独按 Shift 切换模式"
SHIFT_PUNCT_MAP = {
    '！': '1',   # ! = Shift+1, 底层键 1 (shift=False)
    '？': '/',   # ? = Shift+/, 底层键 / (shift=False)
    '（': '9',   # ( = Shift+9, 底层键 9 (shift=False)
    '）': '0',   # ) = Shift+0, 底层键 0 (shift=False)
    '"': "'",    # " = Shift+', 底层键 ' (shift=False)
    '"': "'",    # " = Shift+', 底层键 ' (shift=False)
    '【': '[',   # 【 = Shift+[, 底层键 [ (shift=False)
    '】': ']',   # 】 = Shift+], 底层键 ] (shift=False)
    '—': '-',    # — = Shift+-, 底层键 - (shift=False)
}


# ====== Interception 按键操作 ======
# 按键间仅保留最小驱动延迟，整体打字节奏由外层 speed_min/speed_max 统一控制


def _ic_send_key(key_name):
    """通过 Interception 发送一个按键（down + up）"""
    try:
        key_down(key_name)
        time.sleep(0.02)   # 仅保证驱动可靠性的最小延迟
        key_up(key_name)
        time.sleep(0.01)   # 最小延迟
        return True
    except Exception as e:
        logger.warning("Interception 发送按键失败: %s, err=%s", key_name, e)
        return False


def _ic_send_key_down(key_name):
    """发送按键 down（不释放，用于组合键）"""
    try:
        key_down(key_name, delay=0)
        time.sleep(0.02)
        return True
    except Exception as e:
        logger.warning("Interception key down 失败: %s, err=%s", key_name, e)
        return False


def _ic_send_key_up(key_name):
    """发送按键 up"""
    try:
        key_up(key_name, delay=0)
        time.sleep(0.02)
        return True
    except Exception as e:
        logger.warning("Interception key up 失败: %s, err=%s", key_name, e)
        return False


# ====== SendInput Unicode 输入（五笔无编码字符的补充） ======

INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT(ctypes.Structure):
    class _INPUT(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT)]
    _anonymous_ = ("_input",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_input", _INPUT),
    ]


def _send_unicode_char(char):
    """通过 SendMessage WM_CHAR 直接向目标窗口发送字符。

    完全绕过键盘输入管道，不受 Interception 驱动影响。
    前提：目标窗口（输入框）必须是当前前台焦点窗口。
    """
    try:
        import ctypes.wintypes

        # WM_CHAR = 0x0102
        WM_CHAR = 0x0102

        # 获取当前前台窗口（应该是目标聊天输入框）
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            logger.warning("获取前台窗口失败")
            return False

        # 逐字符发送 WM_CHAR
        code = ord(char)
        result = ctypes.windll.user32.SendMessageW(hwnd, WM_CHAR, code, 0)
        time.sleep(random.uniform(0.02, 0.05))
        return True
    except Exception as e:
        logger.warning("SendMessage WM_CHAR 失败: %s, err=%s", repr(char), e)
        return False









# ====== 动态键盘过滤器（按模式开关 Interception 键盘拦截）=====

_ic_context = None  # Interception 上下文实例，用于动态切换键盘过滤器


def _get_ic_context():
    """获取全局 Interception 上下文（懒加载）。"""
    global _ic_context
    if _ic_context is None and _driver_ok:
        try:
            from interception import Interception
            _ic_context = Interception()
        except Exception as e:
            logger.warning("创建 Interception 上下文失败: %s", e)
    return _ic_context


def _release_keyboard_filter():
    """释放键盘拦截：让 Interception 驱动不再处理任何键盘事件。
    
    效果：
      - keybd_event / SendInput 发出的键盘事件不再被驱动干扰
      - Alt+Numpad 码点输入可以正常工作
      - 鼠标操作不受影响（鼠标设备是独立的）
      - 真人敲键盘也直接穿透（驱动不再拦截）
    """
    ctx = _get_ic_context()
    if ctx is None:
        return False
    try:
        from interception.constants import FilterKeyFlag
        ctx.set_filter(ctx.is_keyboard, FilterKeyFlag.FILTER_KEY_NONE)  # 0x0000 = 不过滤=不拦截
        logger.info("已释放键盘拦截 (FILTER_KEY_NONE)，Alt+Numpad 可用")
        return True
    except Exception as e:
        logger.warning("释放键盘拦截失败: %s", e)
        return False


def _restore_keyboard_filter():
    """恢复键盘拦截：让 Interception 驱动重新处理键盘事件。
    
    五笔模式需要驱动正常拦截键盘才能通过 key_up/key_down 发送按键。
    """
    ctx = _get_ic_context()
    if ctx is None:
        return False
    try:
        from interception.constants import FilterKeyFlag
        ctx.set_filter(ctx.is_keyboard, FilterKeyFlag.FILTER_KEY_ALL)  # 0xFFFF = 全部拦截
        logger.info("已恢复键盘拦截 (FILTER_KEY_ALL)")
        return True
    except Exception as e:
        logger.warning("恢复键盘拦截失败: %s", e)
        return False










def _set_clipboard_text(text):
    """将文本写入系统剪贴板。过滤掉 emoji 表情和非法字符（粘贴模式无法输入表情）。"""
    import re, win32clipboard
    
    # 第一步：过滤完整的 Unicode 表情符号
    cleaned = re.sub(
        r'[\U0001F000-\U0001FFFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F\U0001F900-\U0001FAFF\U0000200D]+',
        '', text)
    
    # 第二步：清除残留的孤立项代理对（emoji 删一半留下的半截字符）
    cleaned = re.sub(r'[\ud800-\udfff]', '', cleaned)
    
    if len(cleaned) != len(text):
        logger.info("粘贴模式已过滤 %d 个特殊字符", len(text) - len(cleaned))
    
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(cleaned, win32clipboard.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()


def _ic_paste_via_clipboard(text):
    """通过 Interception 驱动级 Ctrl+V 粘贴文本。"""
    try:
        _set_clipboard_text(text)

        if not _driver_ok:
            logger.error("Interception 驱动不可用，无法粘贴")
            return False

        _ic_send_key_down('ctrl')
        time.sleep(random.uniform(0.02, 0.06))
        _ic_send_key('v')
        time.sleep(random.uniform(0.02, 0.06))
        _ic_send_key_up('ctrl')
        time.sleep(random.uniform(0.10, 0.25))
        return True
    except Exception as e:
        logger.warning("Interception 剪贴板粘贴失败: %s", e)
        return False





def _handle_clipboard_paste(cmd):
    """处理 clipboard_paste 指令 — 剪贴板粘贴。

    协议:
      输入: {"action": "clipboard_paste", "text": "..."}
      输出: {"status": "ok", "typed": N, "mode": "clipboard_paste"}
    """
    text = cmd.get("text", "")

    if not text:
        return {"status": "ok", "typed": 0, "failed": 0, "mode": "clipboard_paste"}

    total = len(text)

    # 粘贴
    success = _ic_paste_via_clipboard(text)

    if success:
        return {
            "status": "ok",
            "typed": total,
            "failed": 0,
            "mode": "clipboard_paste",
        }
    else:
        return {
            "status": "error",
            "message": "剪贴板粘贴失败",
            "mode": "clipboard_paste",
        }






def _type_wubi_char(target, code):
    """通过 Interception 发送五笔编码 + 空格确认选中

    WindInput 精确模式（TSF 注册后）：
    - 通过 RPC 查 WindInput 码表得到候选位置
    - 确保当前系统输入法是Lin渊五笔（TSF ActivateProfile）
    - 这样查码和出候选是同一个输入法，编码+候选位置完全一致
    - 打编码 → 按空格/数字键选字 → 上屏
    """
    # 首次打字时自动切换到Lin渊五笔
    # 确保查码表和出候选是同一个输入法
    _switch_to_windinput()

    for c in code:
        _ic_send_key(c)

    # 等待输入法生成候选列表
    wait_time = 0.05 if len(code) < 4 else 0.08
    time.sleep(wait_time)

    # 查找目标在候选列表中的位置
    idx = get_candidate_index(target, code)

    if idx == -1:
        # 无候选排序表或找不到，fallback 到空格
        _ic_send_key('space')
    elif idx == 0:
        # 第1位候选：按空格（最可靠）
        _ic_send_key('space')
        logger.debug("五笔空格选中: %s (编码=%s)", repr(target), code)
    elif 1 <= idx <= 8:
        # 第2-9位候选：按数字键 2-9（仅 fallback 模式会出现）
        _ic_send_key(str(idx + 1))
        logger.debug("五笔数字键选中: %s (编码=%s, 候选位=%d)", repr(target), code, idx + 1)
    else:
        # 排在第10位以后，按9兜底
        _ic_send_key('9')
        logger.warning("五笔候选位超9: %s (编码=%s, 候选位=%d)", repr(target), code, idx + 1)

    return True


def _type_punct(char):
    """通过 Interception 发送中文标点

    重要：_ic_send_key 对 shift=True 的符号会内部发送 Shift down/up，
    这会被微软五笔误判为中英文模式切换（英文），导致后续五笔编码输出为字母。
    解决：打完这类标点后立即补一次 Shift 切回中文。
    """
    if char in DIRECT_PUNCT:
        return _ic_send_key(DIRECT_PUNCT[char])

    # 所有需要 Shift 的标点：手动 Shift down → 底层键(shift=False) → Shift up
    # Shift 按住时间 ≥ 60ms，确保微软五笔将其识别为修饰键而非"切换中英文模式"
    # 底层键名在 SHIFT_PUNCT_MAP 中已映射为 shift=False 的键，不会内部再发 Shift
    if char in SHIFT_PUNCT_MAP:
        base_key = SHIFT_PUNCT_MAP[char]
        _ic_send_key_down('shift')
        time.sleep(0.06)  # 按住 Shift 足够长，防止被微软五笔误判为模式切换
        result = _ic_send_key(base_key)
        time.sleep(0.02)
        _ic_send_key_up('shift')
        return result
    return False


# ====== 输入法切换（子进程只负责驱动执行，不做IMM32检测）=====

# 注意：ImmGetDefaultIMEWnd / ImmGetContext 在 Interception 驱动拦截下返回 NULL，
# 因此 IME 状态检测已移到主进程（executor.py）中完成。
# 子进程只负责收到指令后执行驱动 Shift 切换。


def _toggle_ime_via_shift():
    """通过 Interception 驱动模拟单独按 Shift 键，切换输入法中/英文模式。

    WindInput (Lin渊五笔) 支持单独按 Shift 切换中英文模式。
    使用 Interception 驱动发送，确保在键盘拦截层生效。
    """
    try:
        _ic_send_key_down('shift')
        time.sleep(0.05)
        _ic_send_key_up('shift')
        time.sleep(0.15)
        logger.info("[IME] 子进程: 已通过驱动 Shift 执行切换")
        return True
    except Exception as e:
        logger.warning("[IME] 子进程: 驱动 Shift 失败 %s", e)
        return False


def _is_chinese_mode():
    """检测当前输入法是否处于中文模式。

    通过 WindInput RPC 的 System.GetStatus 查询，100% 准确。
    fallback: 无法检测时返回 True（假设中文模式）。
    """
    if _windinput_rpc is not None:
        try:
            status = _windinput_rpc.get_status()
            if status:
                return status.get("chinese_mode", True)
        except Exception:
            pass
    return True  # 默认假设中文模式


def _handle_toggle_ime(cmd):
    """处理 toggle_ime 指令 — 收到后直接执行一次驱动 Shift。

    检测逻辑在主进程 executor.py 中完成，这里只管执行切换。

    协议:
      输入: {"action": "toggle_ime"}
      输出: {"status": "ok", "shifted": bool}
    """
    success = _toggle_ime_via_shift()
    return {"status": "ok", "shifted": success}


def _cycle_ime_profile():
    """通过 Interception 驱动发送 Ctrl+Shift，循环切换系统输入法 profile。

    用于在五笔和非五笔（如拼音26键）之间切换。
    注意：这是在输入法列表中循环，不是切换中/英文模式。
    """
    try:
        _ic_send_key_down('ctrl')
        time.sleep(0.03)
        _ic_send_key_down('shift')
        time.sleep(0.05)
        _ic_send_key_up('shift')
        time.sleep(0.03)
        _ic_send_key_up('ctrl')
        time.sleep(0.3)  # 切换输入法 profile 需要更长的等待
        logger.info("[IME] 子进程: 已通过驱动 Ctrl+Shift 切换输入法 profile")
        return True
    except Exception as e:
        logger.warning("[IME] 子进程: 驱动 Ctrl+Shift 失败 %s", e)
        return False


def _handle_cycle_ime(cmd):
    """处理 cycle_ime 指令 — 发送 Ctrl+Shift 循环切换输入法。

    协议:
      输入: {"action": "cycle_ime"}
      输出: {"status": "ok", "cycled": bool}
    """
    success = _cycle_ime_profile()
    return {"status": "ok", "cycled": success}


# ====== 精确切换到Lin渊五笔（TSF） ======
# 通过 PowerShell 调用 Windows TSF API 激活Lin渊五笔
# 这是唯一可靠的方式：确保查码表和出候选是同一个输入法

_WIND_TSF_CLSID = "{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}"
_WIND_PROFILE_GUID = "{99C2EE31-5C57-45A2-9C63-FB54B34FD90A}"
_WIND_LANGID = 0x0804  # 简体中文

_PS_SWITCH_TO_WIND = r"""
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public class TsfSwitcher {
    [DllImport("msctf.dll", PreserveSig = false)]
    static extern void TF_CreateInputProcessorProfiles(
        out ITfInputProcessorProfiles ppIP);

    [ComImport, Guid("1F02B6C5-7842-4EE6-8A0B-9A24183A95CA")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ITfInputProcessorProfiles
    {
        void Register([In] ref Guid rclsid);
        void Unregister([In] ref Guid rclsid);
        void AddLanguageProfile([In] ref Guid rclsid, [In] short langid,
            [In] ref Guid guidProfile, [In, MarshalAs(UnmanagedType.LPWStr)] string pchDesc,
            [In] int cchDesc, [In, MarshalAs(UnmanagedType.LPWStr)] string pchIconFile,
            [In] int cchFile, [In] int uIconIndex);
        void RemoveLanguageProfile([In] ref Guid rclsid, [In] short langid,
            [In] ref Guid guidProfile);
        void EnumInputProcessorInfo([Out] out IntPtr ppenum);
        void GetDefaultLanguageProfile([In] short langid, [In] ref Guid catid,
            [Out] out Guid pclsid, [Out] out Guid pguidProfile);
        void SetDefaultLanguageProfile([In] short langid, [In] ref Guid rclsid,
            [In] ref Guid guidProfiles);
        void ActivateLanguageProfile([In] ref Guid rclsid, [In] short langid,
            [In] ref Guid guidProfiles);
    }

    public static void ActivateWindInput()
    {
        ITfInputProcessorProfiles profiles;
        TF_CreateInputProcessorProfiles(out profiles);
        Guid clsid = new Guid("99C2EE30-5C57-45A2-9C63-FB54B34FD90A");
        Guid profile = new Guid("99C2EE31-5C57-45A2-9C63-FB54B34FD90A");
        profiles.ActivateLanguageProfile(ref clsid, 0x0804, ref profile);
    }
}
"@
[TsfSwitcher]::ActivateWindInput()
"""

def _switch_to_windinput():
    """精确切换到Lin渊五笔（通过 Windows TSF API）。

    只有当 LookupCandidates RPC 可用时才切换——
    如果 RPC 不可用，说明我们查的不是清风码表，切换了也没意义。
    """
    global _ime_switched_to_wind

    # 只需要切换一次（首次打字时），之后保持
    if _ime_switched_to_wind:
        return True

    # 如果 LookupCandidates 不可用，不切换（查码和出候选不一致就没意义）
    if _lookup_ok is False:
        return False

    try:
        import subprocess
        result = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', _PS_SWITCH_TO_WIND],
            capture_output=True, text=True, timeout=5,
            creationflags=0x08000000 if sys.platform == 'win32' else 0,  # CREATE_NO_WINDOW
        )
        if result.returncode == 0:
            _ime_switched_to_wind = True
            logger.info("[IME] 已切换到Lin渊五笔 (TSF ActivateProfile)")
            return True
        else:
            logger.warning("[IME] 切换Lin渊五笔失败: %s", result.stderr[:200] if result.stderr else "unknown")
            return False
    except Exception as e:
        logger.warning("[IME] 切换Lin渊五笔异常: %s", e)
        return False


# ====== 子进程主入口 ======

def run_subprocess():
    """子进程主循环：从 stdin 读取指令，执行后通过 stdout 返回结果。"""
    # 强制 stdin/stdout 使用 UTF-8（Windows 默认 GBK，父进程发的是 UTF-8）
    sys.stdin.reconfigure(encoding='utf-8', errors='replace')
    sys.stdout.reconfigure(encoding='utf-8')

    _load_wubi()

    try:
        # 通知主进程就绪
        table_info = f"{len(_wubi_table)}字({_wubi_source})" if _wubi_table else "后台解析中"
        lex_bg_status = "running" if (_lex_bg_thread and _lex_bg_thread.is_alive()) else "done"
        _write_result({
            "status": "ready",
            "driver": "interception_wubi" if _driver_ok else "sendinput_fallback",
            "wubi_source": _wubi_source,
            "wubi_table": table_info,
            "lex_bg": lex_bg_status,
        })
        sys.stdout.flush()

        # 主循环
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue

            try:
                cmd = json.loads(line)
            except json.JSONDecodeError:
                _write_result({"status": "error", "message": f"无效 JSON: {line[:50]}"})
                sys.stdout.flush()
                continue

            action = cmd.get("action", "")

            if action == "type_text":
                result = _handle_type_text(cmd)
            elif action == "clipboard_paste":
                result = _handle_clipboard_paste(cmd)
            elif action == "press_enter":
                result = _handle_press_enter()
            elif action == "clear_input":
                result = _handle_clear_input()
            elif action == "press_key":
                result = _handle_press_key(cmd)
            elif action == "mouse_move_click":
                result = _handle_mouse_move_click(cmd)
            elif action == "mouse_click":
                result = _handle_mouse_click(cmd)
            elif action == "mouse_scroll":
                result = _handle_mouse_scroll(cmd)
            elif action == "ping":
                result = {"status": "pong"}
            elif action == "toggle_ime":
                result = _handle_toggle_ime(cmd)
            elif action == "cycle_ime":
                result = _handle_cycle_ime(cmd)
            elif action == "exit":
                break
            else:
                result = {"status": "error", "message": f"未知动作: {action}"}

            _write_result(result)
            sys.stdout.flush()

    except Exception as e:
        logger.error("子进程异常: %s", e, exc_info=True)
        try:
            _write_result({"status": "error", "message": str(e)})
            sys.stdout.flush()
        except Exception:
            pass
    finally:
        logger.info("子进程退出")


def _handle_type_text(cmd):
    """处理 type_text 指令。

    支持的 input_mode:
      - "wubi" (默认): 五笔逐字输入
      - "mixed"       : 智能混合 — 短文本用五笔，长文本用剪贴板（阈值由 mixed_threshold 控制，默认20）
      - "clipboard": 剪贴板粘贴（在 executor 层已转为 clipboard_paste action，此处不应到达）
    """
    text = cmd.get("text", "")
    speed_min = cmd.get("speed_min", 50)
    speed_max = cmd.get("speed_max", 150)
    input_mode = cmd.get("input_mode", "wubi")
    english_paste_threshold = int(cmd.get("english_paste_threshold", 50))
    
    # 视觉识别参数（用于输入法状态检测）
    vision_api_key = cmd.get("vision_api_key")
    vision_model = cmd.get("vision_model")
    vision_base_url = cmd.get("vision_base_url")

    if not text:
        return {"status": "ok", "typed": 0, "failed": 0, "mode": input_mode}

    # [DEBUG] 打印原始输入文本（前100字），确认收到的内容
    logger.info("🔍 [DEBUG输入] text=%s mode=%s len=%d", repr(text[:100]), input_mode, len(text))

    # mixed 模式：根据文字长度和内容类型自动选择输入方式
    #   中文内容（含中文字符）：超过 mixed_threshold → 粘贴，否则五笔
    #   纯英文/无中文内容：超过 english_paste_threshold → 粘贴，否则五笔
    if input_mode == "mixed":
        import re
        chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
        logger.info("mixed模式调试: 总长=%d, 中文=%d, text前50=[%s]", len(text), chinese_chars, repr(text[:50]))

        if chinese_chars > 0:
            # 有中文 → 用混合模式阈值
            threshold = int(cmd.get("mixed_threshold", 20))
            if len(text) > threshold:
                logger.info("mixed模式: 中文内容%d字>%d(mixed), 使用剪贴板粘贴",
                            len(text), threshold)
                return _handle_clipboard_paste({"action": "clipboard_paste", "text": text})
            logger.info("mixed模式: 中文内容%d字<=%d(mixed), 使用五笔输入", len(text), threshold)
        else:
            # 纯英文/无中文 → 用英文粘贴阈值
            eng_thresh = int(english_paste_threshold)
            if len(text) > eng_thresh:
                logger.info("mixed模式: 英文内容%d字>%d(english_paste), 使用剪贴板粘贴",
                            len(text), eng_thresh)
                return _handle_clipboard_paste({"action": "clipboard_paste", "text": text})
            logger.info("mixed模式: 英文内容%d字<=%d(english_paste), 使用五笔输入", len(text), eng_thresh)

        return _handle_type_wubi(text, speed_min, speed_max)

    # wubi 模式（默认）
    return _handle_type_wubi(text, speed_min, speed_max)






def _type_english_char(char):
    """在五笔英文模式下通过驱动发送一个英文字符（按键直接输出字母）"""
    return _ic_send_key(char.lower())


def _is_english_char(char):
    """判断字符是否是英文字母、数字或常见英文标点（可通过英文模式按键输出）"""
    if char.isascii() and (char.isalpha() or char.isdigit()):
        return True
    # 常见英文标点
    if char in ' .,!?;:\'"()-@#$%&*/+=<>{}[]|\\^_~`':
        return True
    return False


def _handle_type_wubi(text, speed_min=50, speed_max=150):
    """五笔逐字输入模式。

    每个中文字符单独打五笔编码 + 空格确认。
    编码全部从 WindInput 输入法同步，和输入法 100% 一致。
    """
    import re

    # 五笔模式无法输入 emoji 和非法字符，全部过滤掉
    _emoji_re = re.compile(
        r'[\U0001F000-\U0001FFFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F'
        r'\U0001F900-\U0001FAFF\U0000200D\U00002702-\U000027B0]'
    )
    _filtered = _emoji_re.sub('', text)

    # 清除 emoji 删一半留下的半截代理对（surrogate pair 残片）
    _filtered = re.sub(r'[\ud800-\udfff]', '', _filtered)

    if len(_filtered) != len(text):
        logger.info("五笔输入已过滤 %d 个特殊字符", len(text) - len(_filtered))
        text = _filtered

    typed = 0
    failed = 0
    failed_chars = []
    total = len(text)
    # 每 HEARTBEAT_INTERVAL 个字发一次心跳
    heartbeat_every = max(3, total // 20)  # 至少每3个字，或总共发约20次心跳

    for i, char in enumerate(text):
        success = False

        # 1. 中文标点（Interception + 映射）
        if not success and _driver_ok and not ('\u4e00' <= char <= '\u9fff'):
            success = _type_punct(char)

        # 2. 五笔编码（Interception）
        if not success and _driver_ok and '\u4e00' <= char <= '\u9fff':
            code = get_wubi_code(char)
            if code:
                idx = get_candidate_index(char, code)
                logger.info("🔍 [DEBUG五笔] 字=%s 编码=%s 候选位=%d (RPC=%s)",
                            repr(char), code, idx,
                            "yes" if _windinput_rpc is not None else "no")
                success = _type_wubi_char(char, code)
            else:
                logger.warning("五笔无编码: %s", repr(char))

        # 3. 无五笔编码的字符用 SendInput Unicode 输入（非降级，是五笔模式的补充）
        if not success:
            success = _send_unicode_char(char)
            if success:
                logger.debug("用 SendInput Unicode 输入: %s", repr(char))

        if success:
            typed += 1
        else:
            failed += 1
            failed_chars.append(char)

        delay = random.uniform(speed_min, speed_max) / 1000.0
        time.sleep(delay)

        # 每 heartbeat_every 个字发送进度心跳，让主进程知道子进程还活着
        if (i + 1) % heartbeat_every == 0:
            _write_result({
                "status": "progress",
                "typed": typed,
                "failed": failed,
                "total": total,
            })
            sys.stdout.flush()

    if failed_chars:
        logger.warning("以下字符输入失败: %s", ''.join(repr(c) for c in failed_chars))

    return {
        "status": "ok",
        "typed": typed,
        "failed": failed,
        "mode": "wubi",
    }





def _handle_press_enter():
    """处理 press_enter 指令。"""
    if not _driver_ok:
        return {"status": "error", "message": "Interception 驱动不可用，无法发送回车"}

    try:
        _ic_send_key('enter')
        time.sleep(0.2)
        return {"status": "ok"}
    except Exception as e:
        logger.warning("Interception 回车失败: %s", e)
        return {"status": "error", "message": f"回车发送失败: {e}"}


def _handle_clear_input():
    """清空输入框（Ctrl+A 全选 + Backspace）。"""
    if not _driver_ok:
        return {"status": "error", "message": "Interception 驱动不可用，无法清空输入框"}

    try:
        _ic_send_key_down('ctrl')
        time.sleep(0.03)
        _ic_send_key('a')
        time.sleep(0.03)
        _ic_send_key_up('ctrl')
        time.sleep(0.1)
        _ic_send_key('backspace')
        time.sleep(0.1)
        return {"status": "ok"}
    except Exception as e:
        logger.error("Interception 清空失败: %s", e)
        return {"status": "error", "message": f"清空输入框失败: {e}"}


def _handle_press_key(cmd):
    """发送一个按键（如 escape）"""
    key_name = cmd.get("key", "").strip().lower()
    if not key_name:
        return {"status": "error", "message": "缺少 key 参数"}

    if not _driver_ok:
        return {"status": "error", "message": "Interception 驱动不可用"}

    try:
        _ic_send_key(key_name)
        time.sleep(0.2)
        return {"status": "ok"}
    except Exception as e:
        logger.error("按键发送失败: %s", e)
        return {"status": "error", "message": f"按键发送失败: {e}"}


def _handle_mouse_move_click(cmd):
    """通过 Interception 驱动移动鼠标（贝塞尔曲线轨迹）并点击。

    协议:
      {"action": "mouse_move_click", "x": 500, "y": 300, "delay": 0.1}
    """
    x = int(cmd.get("x", 0))
    y = int(cmd.get("y", 0))
    delay = float(cmd.get("delay", 0.1))

    if not _mouse_ok:
        return {"status": "error", "message": "Interception 鼠标驱动不可用"}

    try:
        sx, sy = _ic_module.mouse_position()
        logger.info("鼠标点击开始: 目标(%d,%d) 当前光标(%d,%d)", x, y, sx, sy)
        if _bezier_params is not None:
            from pyclick.humancurve import HumanCurve as _HC
            from interception.inputs import move_to as _lib_move_to
            curve = _HC((sx, sy), (x, y), target_points=180)
            # 每步用绝对定位（MOUSE_MOVE_ABSOLUTE），彻底避免 move_relative 的累积误差。
            # move_to 禁用全局参数时直接发送绝对定位事件，单步无延迟、无曲线。
            for pt in curve.points:
                _lib_move_to(round(pt[0]), round(pt[1]), allow_global_params=False)
                time.sleep(random.uniform(0.002, 0.007))
        else:
            _ic_module.move_to(x, y)
        time.sleep(delay)
        pos_before = _ic_module.mouse_position()
        _ic_module.click()
        pos_after = _ic_module.mouse_position()
        logger.info("鼠标点击完成: 目标(%d,%d) click前光标(%d,%d) click后光标(%d,%d)",
                     x, y, pos_before[0], pos_before[1], pos_after[0], pos_after[1])
        return {"status": "ok", "method": "interception"}
    except Exception as e:
        logger.error("Interception 鼠标操作失败: %s", e)
        return {"status": "error", "message": f"鼠标点击失败: {e}"}


def _handle_mouse_click(cmd):
    """直接点击（不移动鼠标），用于双击的第二次点击。
    
    协议:
      {"action": "mouse_click", "x": 500, "y": 300, "delay": 0.05}
    """
    x = int(cmd.get("x", 0))
    y = int(cmd.get("y", 0))
    delay = float(cmd.get("delay", 0.1))

    if not _mouse_ok:
        return {"status": "error", "message": "Interception 鼠标驱动不可用"}

    try:
        time.sleep(delay)
        pos_before = _ic_module.mouse_position()
        # 不传坐标 → _ic_module.click() 跳过 move_to 和 0.3s delay，直接在当前位置点击
        _ic_module.click()
        pos_after = _ic_module.mouse_position()
        logger.info("直接鼠标点击: 目标(%d,%d) click前光标(%d,%d) click后光标(%d,%d)",
                     x, y, pos_before[0], pos_before[1], pos_after[0], pos_after[1])
        return {"status": "ok", "method": "interception_click_only"}
    except Exception as e:
        logger.error("Interception 直接点击失败: %s", e)
        return {"status": "error", "message": f"直接点击失败: {e}"}


def _handle_mouse_scroll(cmd):
    """通过 Interception 驱动在指定位置滚动鼠标滚轮。

    协议:
      {"action": "mouse_scroll", "x": 500, "y": 300,
       "direction": "down", "times": 8}
    """
    x = int(cmd.get("x", 0))
    y = int(cmd.get("y", 0))
    direction = str(cmd.get("direction", "down")).lower()
    if direction not in ("up", "down"):
        direction = "down"
    times = max(1, int(cmd.get("times", 1)))

    if not _mouse_ok:
        return {"status": "error", "message": "Interception 鼠标驱动不可用"}

    try:
        _ic_module.move_to(x, y)
        time.sleep(0.05)
        for _ in range(times):
            _ic_module.scroll(direction)
            time.sleep(0.03)
        logger.info("鼠标滚动完成: pos=(%d,%d) direction=%s times=%d", x, y, direction, times)
        return {"status": "ok", "method": "interception_scroll"}
    except Exception as e:
        logger.error("Interception 滚动失败: %s", e)
        return {"status": "error", "message": f"鼠标滚动失败: {e}"}


def _write_result(result):
    """向 stdout 写入 JSON 结果"""
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    run_subprocess()
