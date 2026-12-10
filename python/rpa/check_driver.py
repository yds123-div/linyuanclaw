# -*- coding: utf-8 -*-
"""
Interception 驱动检测与修复工具（独立命令行版）

用法:
  check-driver.exe check                   - 仅检测
  check-driver.exe install [exe_path]      - 检测并安装（如需要）
  check-driver.exe repair [exe_path]       - 强制重装

输出: JSON Lines 格式（每行一个 JSON 对象）
"""

import ctypes
import json
import os
import subprocess
import sys

GENERIC_READ = 0x80000000
OPEN_EXISTING = 3
INVALID_HANDLE = -1


def jl(data):
    """输出一行 JSON"""
    print(json.dumps(data, ensure_ascii=False, separators=(',', ':')), flush=True)


def check_device_handles():
    """检测 20 个 interception 设备句柄是否可用"""
    kb_ok = 0
    ms_ok = 0
    for i in range(20):
        name = f"\\\\.\\interception{i:02d}"
        handle = ctypes.windll.kernel32.CreateFileA(
            name.encode(), GENERIC_READ, 0, 0, OPEN_EXISTING, 0, 0
        )
        ok = handle != INVALID_HANDLE and handle != 0xFFFFFFFF
        if ok:
            ctypes.windll.kernel32.CloseHandle(handle)
            if i < 10:
                kb_ok += 1
            else:
                ms_ok += 1
    return kb_ok, ms_ok


def check_service(name):
    """检查服务状态"""
    try:
        r = subprocess.run(
            ['sc.exe', 'query', name], capture_output=True, text=True, timeout=10
        )
        out = r.stdout
        exists = 'RUNNING' in out or 'STOPPED' in out or 'START_PENDING' in out
        running = 'RUNNING' in out
        return {'exists': exists, 'running': running}
    except Exception:
        return {'exists': False, 'running': False}


def check_upper_filters(guid):
    """检查 UpperFilters 注册表"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            f"SYSTEM\\CurrentControlSet\\Control\\Class\\{guid}",
            0, winreg.KEY_READ
        )
        value, _ = winreg.QueryValueEx(key, "UpperFilters")
        winreg.CloseKey(key)
        if isinstance(value, list):
            value = ','.join(value)
        return {'exists': True, 'value': str(value)}
    except Exception:
        return {'exists': False, 'value': ''}


def check_driver_files():
    """检查驱动文件"""
    windir = os.environ.get('SystemRoot', r'C:\Windows')
    kb_path = os.path.join(windir, 'System32', 'drivers', 'keyboard.sys')
    ms_path = os.path.join(windir, 'System32', 'drivers', 'mouse.sys')
    kb = os.path.isfile(kb_path)
    ms = os.path.isfile(ms_path)
    return {
        'keyboard_sys': kb,
        'mouse_sys': ms,
        'kb_size': os.path.getsize(kb_path) if kb else 0,
        'ms_size': os.path.getsize(ms_path) if ms else 0,
    }


def check_test_signing():
    """检查是否开启了测试签名"""
    try:
        r = subprocess.run(
            ['bcdedit', '/enum'], capture_output=True, timeout=10
        )
        out = r.stdout.decode('gbk', errors='ignore')
        return 'testsigning' in out and 'Yes' in out.split('testsigning')[1].split('\n')[0]
    except Exception:
        return False


def find_installer():
    """查找 install-interception.exe"""
    candidates = []
    if getattr(sys, 'frozen', False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), 'install-interception.exe'))
    # 冻结后的 check-driver.exe 位于 python/rpa/dist/，安装器在上一级 python/rpa/
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    candidates.extend([
        os.path.join(exe_dir, 'install-interception.exe'),
        os.path.join(os.path.dirname(exe_dir), 'install-interception.exe'),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-interception.exe'),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'install-interception.exe'),
        os.path.join(os.getcwd(), 'install-interception.exe'),
    ])
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def run_install(exe_path):
    """执行 install-interception.exe /install"""
    try:
        r = subprocess.run(
            [exe_path, '/install'], capture_output=True, text=True, timeout=60,
            cwd=os.path.dirname(exe_path)
        )
        return r.returncode, r.stdout + r.stderr
    except Exception as e:
        return -1, str(e)


def main():
    if len(sys.argv) < 2:
        jl({'s': 'done', 'r': 'error', 'msg': 'Usage: check-driver.exe <check|install|repair> [installer_path]'})
        sys.exit(1)

    mode = sys.argv[1].lower()
    installer = sys.argv[2] if len(sys.argv) > 2 else None

    jl({'s': 'info', 'm': 'Interception driver tool v1.0', 'mode': mode})

    # 1. 设备句柄检测
    jl({'s': 'info', 'm': 'Checking device handles...'})
    kb_n, ms_n = check_device_handles()
    kb_ok = kb_n > 0
    ms_ok = ms_n > 0
    jl({'s': 'handles', 'kb': kb_ok, 'ms': ms_ok, 'kb_n': kb_n, 'ms_n': ms_n})

    # 2. 服务检测
    kb_svc = check_service('keyboard')
    ms_svc = check_service('mouse')
    jl({'s': 'services', 'kb': kb_svc, 'ms': ms_svc})

    # 3. UpperFilters 检测
    kb_f = check_upper_filters('{4D36E96B-E325-11CE-BFC1-08002BE10318}')
    ms_f = check_upper_filters('{4D36E96F-E325-11CE-BFC1-08002BE10318}')
    jl({'s': 'filters', 'kb': kb_f, 'ms': ms_f})

    # 4. 驱动文件
    files = check_driver_files()
    jl({'s': 'files', 'kb_sys': files['keyboard_sys'], 'ms_sys': files['mouse_sys']})

    # 5. 测试签名
    ts = check_test_signing()
    jl({'s': 'signing', 'ts': ts})

    need_install = not kb_ok or not ms_ok

    if mode == 'check':
        if need_install:
            jl({'s': 'done', 'r': 'missing', 'msg': 'Driver not available', 'kb': kb_ok, 'ms': ms_ok})
        else:
            jl({'s': 'done', 'r': 'ok', 'msg': 'Driver working', 'kb_n': kb_n, 'ms_n': ms_n})
        return

    # install / repair 模式
    if not need_install and mode == 'install':
        jl({'s': 'done', 'r': 'ok', 'msg': 'Already working'})
        return

    # 查找安装程序
    exe = installer or find_installer()
    if not exe or not os.path.isfile(exe):
        jl({'s': 'done', 'r': 'error', 'msg': 'install-interception.exe not found', 'path': exe or ''})
        sys.exit(1)

    jl({'s': 'info', 'm': f'Installer: {exe}'})

    if mode == 'repair':
        jl({'s': 'info', 'm': 'Removing old services...'})
        subprocess.run(['sc.exe', 'delete', 'keyboard'], capture_output=True, timeout=10)
        subprocess.run(['sc.exe', 'delete', 'mouse'], capture_output=True, timeout=10)

    jl({'s': 'info', 'm': 'Running install-interception.exe /install ...'})
    code, out = run_install(exe)
    jl({'s': 'inst_result', 'code': code, 'out': out.strip()})

    # 安装后检测
    import time
    time.sleep(2)
    kb_n2, ms_n2 = check_device_handles()
    kb_ok2 = kb_n2 > 0
    ms_ok2 = ms_n2 > 0
    kb_svc2 = check_service('keyboard')
    ms_svc2 = check_service('mouse')
    jl({'s': 'post_check', 'kb': kb_ok2, 'ms': ms_ok2, 'kb_n': kb_n2, 'ms_n': ms_n2})

    svc_run = kb_svc2['running'] and ms_svc2['running']
    handles_ok = kb_ok2 and ms_ok2

    if handles_ok:
        jl({'s': 'done', 'r': 'ok', 'msg': 'Driver installed OK', 'kb_n': kb_n2, 'ms_n': ms_n2, 'reboot': False})
    elif svc_run:
        jl({'s': 'done', 'r': 'reboot_required', 'msg': 'Services running but handles not ready, reboot needed', 'reboot': True})
    else:
        need_ts = not ts
        sug = 'Run as Admin: bcdedit /set testsigning on  then reboot' if need_ts else 'Run as Admin: install-interception.exe /install'
        jl({'s': 'done', 'r': 'install_failed', 'msg': 'Driver install failed', 'code': code, 'out': out.strip(), 'need_ts': need_ts, 'sug': sug})


if __name__ == '__main__':
    main()
