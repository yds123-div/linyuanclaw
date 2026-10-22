# -*- coding: utf-8 -*-
"""
Lin渊Claw - 安全保护模块（反调试 + 完整性校验 + Hook 检测）
本模块仅依赖 stdlib，无项目内部导入，避免循环依赖。
Cython 编译后为 .pyd，防止反编译暴露安全逻辑。

v2: 加固容错性 — 兼容多种 .lc_intg 格式，校验失败写日志便于排查
"""
import sys
import os
import ctypes
import hashlib
import threading
import time


def _f1():
    """静默退出"""
    try:
        ctypes.windll.kernel32.ExitProcess(0)
    except Exception:
        os._exit(0)


def _write_log(msg):
    """出错时写日志文件（便于排查启动失败原因）"""
    try:
        _log_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.join(os.path.dirname(__file__), 'logs')
        os.makedirs(_log_dir, exist_ok=True)
        _lf = os.path.join(_log_dir, 'sec_error.log')
        with open(_lf, 'a', encoding='utf-8') as f:
            f.write('[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


def _s0():
    """反调试检测"""
    try:
        if ctypes.windll.kernel32.IsDebuggerPresent():
            _f1()
        _b = ctypes.c_bool(False)
        ctypes.windll.kernel32.CheckRemoteDebuggerPresent(
            ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(_b)
        )
        if _b.value:
            _f1()
        try:
            class _P(ctypes.Structure):
                _fields_ = [
                    ("R", ctypes.c_void_p * 6), ("P", ctypes.c_void_p),
                    ("R2", ctypes.c_void_p * 2), ("U", ctypes.c_void_p),
                    ("R3", ctypes.c_void_p),
                ]
            _p = _P()
            if ctypes.windll.ntdll.NtQueryInformationProcess(
                ctypes.windll.kernel32.GetCurrentProcess(), 0,
                ctypes.byref(_p), ctypes.sizeof(_p), None
            ) == 0 and _p.R3 != 0:
                _f1()
        except Exception:
            pass
    except Exception:
        pass


def _g1():
    """生成校验文件（开发模式自动生成，仅校验 main.exe）"""
    try:
        _e = sys.executable
        if not _e or not os.path.isfile(_e):
            return
        _h = hashlib.sha256(open(_e, 'rb').read()).hexdigest()
        _sz = str(os.path.getsize(_e))
        _rel = os.path.basename(_e)
        open(os.path.join(os.path.dirname(_e), '.lc_intg'), 'w').write(
            '%s|%s|%s\n' % (_h, _sz, _rel)
        )
    except Exception:
        pass


def _parse_intg_line(line):
    """
    解析 .lc_intg 单行，兼容两种格式：
      1) hash|size|filename  （原生格式）
      2) hash  filename       （sha256sum 格式，size 从文件动态获取）
    返回 (hash, size, relpath) 或 None（格式无法识别）
    """
    line = line.strip()
    if not line:
        return None

    # 格式1: hash|size|filename
    if '|' in line:
        parts = line.split('|')
        if len(parts) == 3:
            return tuple(parts)

    # 格式2: sha256sum 输出格式 "hash  filename" 或 "hash *filename"
    # 去掉 Windows \r
    line = line.rstrip('\r')
    # SHA256 哈希固定 64 字符
    if len(line) > 68:  # 至少 64(hash) + 2(空格) + 1(filename最小)
        maybe_hash = line[:64]
        rest = line[64:].lstrip()
        if rest and all(c in '0123456789abcdef' for c in maybe_hash):
            return (maybe_hash, None, rest.lstrip('*'))  # size=None 表示需要动态获取

    return None


def _verify_one(base_dir, h, s, rel):
    """校验单个文件。返回 True=通过, False=失败"""
    fp = os.path.join(base_dir, rel.replace('/', os.sep))
    if not os.path.isfile(fp):
        return False
    actual_sz = str(os.path.getsize(fp))
    if s is not None and actual_sz != s:
        return False
    actual_h = hashlib.sha256(open(fp, 'rb').read()).hexdigest()
    if actual_h != h:
        return False
    return True


def _s1():
    """防篡改校验 - 兼容多种 .lc_intg 格式"""
    try:
        _e = sys.executable
        if not _e or not os.path.isfile(_e):
            return
        _base = os.path.dirname(_e)
        _ck = os.path.join(_base, '.lc_intg')

        if not os.path.isfile(_ck):
            # 无校验文件 → 自动生成（仅校验 main.exe）
            _g1()
            return

        raw = open(_ck, 'r').read().strip()
        if not raw:
            _g1()  # 空文件 → 自动生成
            return

        lines = raw.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        fail_count = 0
        total_count = 0
        first_fail_reason = ''

        for _line in lines:
            parsed = _parse_intg_line(_line)
            if parsed is None:
                continue  # 跳过无法识别的行（不因此退出）
            total_count += 1
            h, s, rel = parsed
            if not _verify_one(_base, h, s, rel):
                fail_count += 1
                if fail_count == 1:
                    first_fail_reason = '文件篡改/缺失: %s' % rel

        # 只要有任何文件校验失败就退出
        if fail_count > 0:
            _write_log('完整性校验失败: %s (%d/%d 文件异常)' % (first_fail_reason, fail_count, total_count))
            _f1()

    except Exception as ex:
        _write_log('完整性校验异常: %s' % str(ex))
        # 校验过程本身异常不退出（可能是临时文件锁等），只记录


def _s2():
    """运行时完整性循环检测（降低频率 + 容错）"""
    def _w():
        time.sleep(60)  # 首次检查延迟 60s（给启动留足时间）
        while True:
            time.sleep(300)  # 每 5 分钟检查一次
            try:
                _e = sys.executable
                if not _e:
                    continue
                _base = os.path.dirname(_e)
                _ck = os.path.join(_base, '.lc_intg')
                if not os.path.isfile(_ck):
                    continue  # 运行时无校验文件则跳过（不退出）

                raw = open(_ck, 'r', encoding='utf-8', errors='ignore').read().strip()
                if not raw:
                    continue

                lines = raw.replace('\r\n', '\n').replace('\r', '\n').split('\n')
                for _line in lines:
                    parsed = _parse_intg_line(_line)
                    if parsed is None:
                        continue
                    h, s, rel = parsed
                    if not _verify_one(_base, h, s, rel):
                        _write_log('运行时完整性检测失败: %s' % rel)
                        _f1()
                        return
            except Exception:
                pass  # 运行时不因临时错误退出

    threading.Thread(target=_w, daemon=True).start()


def init_protection():
    """安全保护入口：反调试 + 完整性校验 + 运行时守卫 + Hook 框架检测"""
    # Layer 1: 反调试
    _s0()
    # Layer 2: 静态完整性校验
    _s1()
    # Layer 3: 运行时完整性循环
    _s2()
    # Layer 4: Hook 框架 / 激活状态检测
    try:
        from _security_core import _check_activation_status, _detect_hook_frameworks, _derive_key
        _act = _check_activation_status()
        _hkf = _detect_hook_frameworks()
        _dk = _derive_key('lc2_internal', 'env_check')
        # 检测到 Hook 框架注入 → 静默退出
        if _hkf:
            _f1()
    except Exception:
        pass
