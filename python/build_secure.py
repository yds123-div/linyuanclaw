# -*- coding: utf-8 -*-
"""
LinYuanClaw - 安全构建脚本（Cython + PyInstaller）
防护层级:
  Layer 1: Cython 编译 .py → .pyd (C 扩展, AI 逆向只能看汇编)
  Layer 2: PyInstaller 打包 (compiled exe)
  Layer 3: 反调试 (IsDebuggerPresent + CheckRemoteDebuggerPresent + NtQueryInformationProcess)
  Layer 4: SHA-256 完整性校验 (启动+运行时循环检测)
  Layer 5: 防篡改 (校验文件大小+哈希，不匹配静默退出)
"""
import os, sys, shutil, subprocess, hashlib

PYTHON_DIR = os.path.dirname(os.path.abspath(__file__))
PYTHON_EXE = sys.executable
PROJECT_ROOT = os.path.dirname(PYTHON_DIR)

# 所有需要保护的模块（Cython 编译为 .pyd 机器码）
ALL_MODULES = [
    # ====== detection 子模块 ======
    "detection/rate_limiter.py",
    "detection/message_monitor.py",
    "detection/red_dot_detector.py",
    "detection/bubble_verifier.py",
    "detection/debug_recorder.py",
    # ====== ai 子模块 ======
    "ai/vision_analyzer.py",
    "ai/reply_generator.py",
    "ai/chat_memory.py",
    "ai/chat_modes.py",
    "ai/human_transfer.py",
    "ai/knowledge_base.py",
    "ai/script_lookup.py",
    "ai/skill_loader.py",
    "ai/token_stats_storage.py",
    # ====== rpa 子模块 ======
    "rpa/executor.py",
    "rpa/type_helper.py",  # 独立子进程入口，不能替换为占位 .py
    "rpa/windinput_rpc.py",  # WindInput (Lin渊五笔) RPC 客户端
    # ====== utils ======
    "utils/window_helper.py",
    # ====== ocr ======
    "ocr/ocr_engine.py",
    # ====== 根目录模块 ======
    "auth.py",
    "config_manager.py",
    "business_api.py",
    # 诱饵/安全模块（增加逆向分析成本）
    "_security_core.py",
    # ====== 授权代理模块 ======
    "auth_proxy.py",
    # ====== core 模块 ======
    # core 共享状态 + 辅助工具
    "core/globals.py",
    "core/app_helpers.py",
    # core 安全保护（反调试+完整性校验+Hook检测，从 main.py 拆出）
    "core/security.py",
    # core 前端 JS 加密/解密（AES-256-GCM，密钥从 _security_core 派生）
    "core/crypto_helper.py",
    # core 初始化（配置/组件/日志，从 main.py 拆出）
    "core/app_init.py",
    # core 聊天识别与回复引擎
    "core/chat_recognizer.py",
    "core/chat_replier.py",
    # ====== API 路由模块 ======
    "api/routes_core.py",  # 修复：Request 导入移到模块顶层，Cython 可正确解析
    "api/routes_memory.py",
    "api/routes_features.py",
    "api/routes_report.py",
    # API Token 校验中间件
    "api/auth_middleware.py",
    # 手机遥控访问控制
    "api/mobile_access.py",
    "api/routes_mobile.py",
]


def find_msvc():
    """查找 MSVC vcvarsall.bat"""
    vswhere = r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe"
    if os.path.isfile(vswhere):
        r = subprocess.run(
            [vswhere, "-latest", "-property", "installationPath",
             "-products", "*",
             "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"],
            capture_output=True, text=True
        )
        if r.returncode == 0 and r.stdout.strip():
            path = r.stdout.strip()
            va = os.path.join(path, "VC", "Auxiliary", "Build", "vcvarsall.bat")
            if os.path.isfile(va):
                return va
    for base in [r"C:\Program Files (x86)\Microsoft Visual Studio\2022",
                  r"C:\Program Files\Microsoft Visual Studio\2022"]:
        for edition in ["BuildTools", "Community", "Professional", "Enterprise"]:
            va = os.path.join(base, edition, "VC", "Auxiliary", "Build", "vcvarsall.bat")
            if os.path.isfile(va):
                return va
    return None


def run(cmd, cwd=None, check=True, capture=False):
    """执行命令 (修复版)
    
    关键修复: 在 Git Bash 环境中 shell=True 使用的是 bash 而不是 cmd.exe，
    导致 Windows bat 文件无法正确执行。改为通过 cmd.exe /c 显式调用。
    """
    cmd_str = ' '.join(cmd) if isinstance(cmd, list) else cmd
    print(f"  > {cmd_str}", flush=True)
    # 通过 cmd.exe /c 调用，避免 Git Bash 的 shell=True 问题
    if isinstance(cmd, list):
        actual_cmd = ["cmd.exe", "/c"] + cmd
    else:
        actual_cmd = ["cmd.exe", "/c", cmd]
    kwargs = {"cwd": cwd or PYTHON_DIR}  # shell=False
    if capture:
        kwargs["capture_output"] = True
        kwargs["text"] = True
        kwargs["encoding"] = "gbk"
        kwargs["errors"] = "replace"
    r = subprocess.run(actual_cmd, **kwargs)
    if check and r.returncode != 0:
        if capture and r.stderr:
            print(f"[ERROR] {r.stderr.strip()[-300:]}", flush=True)
        sys.exit(r.returncode)
    return r


def check_deps():
    print("[check] Python:", sys.version.split()[0])
    print("[check] Cython...")
    try:
        import Cython
        print(f"  Cython {Cython.__version__}")
    except ImportError:
        print("[ERROR] pip install cython")
        sys.exit(1)

    # MSVC
    print("[check] MSVC compiler...")
    vcvarsall = find_msvc()
    if vcvarsall:
        print(f"  Found: {vcvarsall}")
    else:
        print("  [WARN] Not found — Cython compilation disabled")

    # UPX
    upx = shutil.which("upx")
    print(f"[check] UPX: {'found' if upx else 'not found (optional)'}")

    return vcvarsall


def prepare_build_dir(build_dir):
    print("\n[1/6] Preparing build directory...")
    if os.path.exists(build_dir):
        shutil.rmtree(build_dir)
    os.makedirs(build_dir)

    # 不应复制到打包目录的文件（仅构建脚本本身）
    _exclude_files = {
        'build_secure.py',       # 构建脚本本身
        'cleanup_third_party_py.py',  # 清理脚本（不需要打入包内）
        'obfuscate_frontend_js.py',   # JS混淆脚本（不需要打入包内）
        '.gitkeep',
    }

    for item in os.listdir(PYTHON_DIR):
        if item in _exclude_files:
            continue
        src = os.path.join(PYTHON_DIR, item)
        dst = os.path.join(build_dir, item)
        if os.path.isdir(src):
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
                '__pycache__', '*.pyc', 'dist', 'build', '_secure_build',
                '_pyarmor_output', '_cy_test', '_cython_work', '*.c',
                '*.spec',
            ))
        else:
            shutil.copy2(src, dst)

    for d in ['dist', 'build']:
        p = os.path.join(build_dir, d)
        if os.path.exists(p):
            shutil.rmtree(p)
    for root, dirs, files in os.walk(build_dir):
        for d in list(dirs):
            if d == '__pycache__':
                shutil.rmtree(os.path.join(root, d))

    print(f"  [OK] Copied to {build_dir}")


def cython_compile(build_dir, vcvarsall):
    """Layer 1: Cython 编译 .py → .pyd (修复版)
    
    关键改进:
    1. 预获取 MSVC 环境变量，不用 bat 中间文件
    2. 直接用 subprocess.run([cl_exe_full_path, ...], env=msvc_env) 编译
    3. /OUT: 路径引号完整包裹文件路径
    4. 所有 subprocess 调用都不用 shell=True
    """
    print("\n[2/6] Cython compilation (.py → .pyd machine code)...", flush=True)

    if not vcvarsall:
        print("  [SKIP] No MSVC compiler")
        return ALL_MODULES[:]

    # Python 安装根目录
    python_root = getattr(sys, 'base_prefix', sys.prefix)
    python_include = os.path.join(python_root, 'include')
    pyver = f"{sys.version_info.major}{sys.version_info.minor}"
    python_lib_file = os.path.join(python_root, 'libs', f'python{pyver}.lib')

    if not os.path.isfile(python_lib_file):
        print(f"  [SKIP] {python_lib_file} not found")
        return ALL_MODULES[:]

    print(f"  Python root: {python_root}", flush=True)
    print(f"  Python lib: {python_lib_file}", flush=True)

    # 预获取 MSVC 环境变量 (通过 cmd.exe /c 获取 vcvarsall.bat 初始化后的 env)
    # 关键: 用列表参数传给 cmd.exe，避免引号冲突
    print("  Getting MSVC environment...", flush=True)
    env_r = subprocess.run(
        ['cmd.exe', '/c', 'call', vcvarsall, 'x64', '&&', 'set'],
        capture_output=True, text=True, encoding='gbk', errors='replace', timeout=60
    )
    msvc_env_extra = {}
    for line in (env_r.stdout or '').split('\n'):
        line = line.strip()
        if '=' in line:
            key, _, val = line.partition('=')
            msvc_env_extra[key] = val

    if 'INCLUDE' not in msvc_env_extra or 'LIB' not in msvc_env_extra:
        print("  [FAIL] MSVC env incomplete!")
        return ALL_MODULES[:]

    # 以当前环境为基础，用 MSVC 环境覆盖
    msvc_env = {**os.environ, **msvc_env_extra}

    # 找到 cl.exe 完整路径 (Git Bash 下 subprocess 无法在 PATH 中搜索到 cl.exe)
    cl_exe = None
    for p in msvc_env.get('PATH', '').split(';'):
        candidate = os.path.join(p, 'cl.exe')
        if os.path.isfile(candidate):
            cl_exe = candidate
            break
    if not cl_exe:
        print("  [FAIL] cl.exe not found in MSVC PATH!")
        return ALL_MODULES[:]

    print(f"  cl.exe: {cl_exe}", flush=True)
    print(f"  MSVC env: INCLUDE={len(msvc_env_extra.get('INCLUDE', '').split(';'))} paths, "
          f"LIB={len(msvc_env_extra.get('LIB', '').split(';'))} paths", flush=True)

    # 直接在 Python 中逐模块编译
    import glob as _glob
    errors = 0
    ok_count = 0
    compiled = []
    failed = []

    for i, mod_rel in enumerate(ALL_MODULES):
        total = len(ALL_MODULES)
        mod_name = mod_rel[:-3].replace("/", ".")
        parts = mod_rel[:-3].split("/")
        basename = parts[-1]

        print(f"  [{i+1}/{total}] {mod_name}...", end=" ", flush=True)

        py_file = os.path.join(build_dir, mod_rel.replace("/", os.sep))
        if not os.path.isfile(py_file):
            print("SKIP(not found)", flush=True)
            errors += 1
            failed.append(mod_rel)
            continue

        try:
            # Step 1: Cython .py -> .c
            r = subprocess.run(
                [PYTHON_EXE, "-m", "cython", "-3", py_file, "--no-docstrings"],
                capture_output=True, text=True, encoding="gbk", errors="replace", timeout=120
            )
            if r.returncode != 0:
                print(f"FAIL(cython rc={r.returncode})", flush=True)
                if r.stderr:
                    for line in r.stderr.strip().split('\n')[-3:]:
                        if line.strip():
                            print(f"        {line.strip()[:120]}", flush=True)
                errors += 1
                failed.append(mod_rel)
                continue

            c_file = os.path.splitext(py_file)[0] + ".c"
            if not os.path.isfile(c_file):
                print("FAIL(no .c generated)", flush=True)
                errors += 1
                failed.append(mod_rel)
                continue

            # Step 2: cl.exe .c -> .pyd
            target_dir = os.path.join(build_dir, *parts[:-1]) if len(parts) > 1 else build_dir
            out_pyd = os.path.join(target_dir, f"{basename}.cp{pyver}-win_amd64.pyd")

            cl_cmd = [
                cl_exe, "/LD", "/MD", "/O2",
                f"/I{python_include}",
                c_file,
                "/link",
                f"/EXPORT:PyInit_{basename}",
                python_lib_file,
                f"/OUT:{out_pyd}",
            ]

            r = subprocess.run(
                cl_cmd,
                capture_output=True, text=True, encoding="gbk", errors="replace",
                timeout=120, env=msvc_env, cwd=build_dir
            )

            pyd_pattern = os.path.join(target_dir, f"{basename}*.pyd")
            pyd_files = _glob.glob(pyd_pattern)
            if pyd_files:
                ok_count += 1
                compiled.append(mod_rel)
                if os.path.isfile(c_file):
                    os.remove(c_file)
                print(f"OK ({os.path.getsize(pyd_files[0])//1024}KB)", flush=True)
            else:
                errors += 1
                failed.append(mod_rel)
                print(f"FAIL(cl rc={r.returncode})", flush=True)
                if r.stderr:
                    for line in r.stderr.strip().split('\n')[-5:]:
                        if line.strip():
                            print(f"        {line.strip()[:120]}", flush=True)
                if os.path.isfile(c_file):
                    os.remove(c_file)

        except subprocess.TimeoutExpired:
            errors += 1
            failed.append(mod_rel)
            print("TIMEOUT(120s)", flush=True)
            if os.path.isfile(c_file):
                os.remove(c_file)
        except Exception as e:
            errors += 1
            failed.append(mod_rel)
            print(f"ERROR: {e}", flush=True)

    # 清理中间文件
    for root, dirs, files in os.walk(build_dir):
        for f in files:
            if f.endswith(".c") or f.endswith(".obj") or f.endswith(".lib") or f.endswith(".exp"):
                try:
                    os.remove(os.path.join(root, f))
                except:
                    pass

    print(f"\n  Cython: {ok_count} compiled to .pyd, {errors} failed", flush=True)
    return failed


def patch_spec_for_pyd(build_dir, spec_path):
    """在 PyInstaller spec 中注入 Cython 编译的 .pyd 文件到 binaries"""
    import glob
    pyd_files = glob.glob(os.path.join(build_dir, "**/*.pyd"), recursive=True)
    # 排除 dist 和 build 目录中的 .pyd（那些是 PyInstaller 自己的输出）
    source_pyds = [p for p in pyd_files
                   if 'dist' not in p and 'build' not in p
                   and '__pycache__' not in p and '.pyc' not in p]
    if not source_pyds:
        return 0

    with open(spec_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 生成 binaries 列表
    pyd_binary_lines = []
    for pyd in source_pyds:
        rel = os.path.relpath(pyd, build_dir).replace(os.sep, '/')
        dest_dir = os.path.dirname(rel).replace('/', os.sep) if os.path.dirname(rel) else '.'
        pyd_binary_lines.append(
            f"    (os.path.join(SPEC_DIR, {repr(rel)}), {repr(dest_dir)}),"
        )

    inject_block = "\n# ====== Cython .pyd modules (auto-injected by build_secure.py) ======\nbinaries.extend([\n" + "\n".join(pyd_binary_lines) + "\n])\n"

    # 在 excludes 列表之后、Analysis 之前插入
    marker = "a = Analysis("
    if marker in content:
        content = content.replace(marker, inject_block + "\n" + marker)
    else:
        # 回退：追加到文件末尾
        content += "\n" + inject_block

    with open(spec_path, 'w', encoding='utf-8') as f:
        f.write(content)

    print(f"  [PATCH] {len(source_pyds)} .pyd files injected into {os.path.basename(spec_path)}")
    return len(source_pyds)


def copy_pyd_to_dist(build_dir, dist_dir):
    """将 Cython 编译的 .pyd 复制到 PyInstaller dist 目录"""
    import glob
    pyd_files = glob.glob(os.path.join(build_dir, "**/*.pyd"), recursive=True)
    source_pyds = [p for p in pyd_files
                   if 'dist' not in p and 'build' not in p
                   and '__pycache__' not in p]
    if not source_pyds:
        return 0
    copied = 0
    for pyd in source_pyds:
        rel = os.path.relpath(pyd, build_dir)
        dest = os.path.join(dist_dir, '_internal', rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(pyd, dest)
        copied += 1
    print(f"  [COPY] {copied} .pyd files -> dist/_internal/")
    return copied


def pyinstaller_build(build_dir):
    """Layer 3: PyInstaller 打包"""
    print("\n[4/6] PyInstaller packing...")

    for d in ['dist', 'build']:
        p = os.path.join(build_dir, d)
        if os.path.exists(p):
            shutil.rmtree(p)

    # 注入 Cython .pyd 到 spec 文件，确保 PyInstaller 收集它们
    main_spec = os.path.join(build_dir, 'main.spec')
    patch_spec_for_pyd(build_dir, main_spec)

    # 打包 main.exe
    run([PYTHON_EXE, '-m', 'PyInstaller', 'main.spec', '--noconfirm', '--clean', '--log-level', 'WARN'],
        cwd=build_dir)

    exe = os.path.join(build_dir, 'dist', 'linyuanclaw_backend', 'main.exe')
    # PyInstaller 6.x COLLECT bug: exe 可能未被复制到 dist，从 workpath 兜底
    if not os.path.exists(exe):
        wp_exe = os.path.join(build_dir, 'build', 'main', 'main.exe')
        if os.path.exists(wp_exe):
            os.makedirs(os.path.dirname(exe), exist_ok=True)
            shutil.copy2(wp_exe, exe)
            print(f"  [FIX] main.exe recovered from workpath (PyInstaller 6.x COLLECT bug)")
        else:
            print(f"[ERROR] {exe} not found!")
            sys.exit(1)
    print(f"  [OK] {exe}")

    # 手动复制 .pyd 到 dist（双保险：确保 spec 注入万一失败也能工作）
    copy_pyd_to_dist(build_dir, os.path.join(build_dir, 'dist', 'linyuanclaw_backend'))

    # 打包 type_helper.exe（独立子进程，用于 RPA 键鼠操作）
    # type_helper.py 是 PyInstaller 入口文件，不能用 Cython 编译（入口模块不经过 import）
    # PyInstaller 会把 .py 编译成字节码嵌入 exe，已有反调试+完整性校验保护
    r = run([PYTHON_EXE, '-m', 'PyInstaller', 'type_helper.spec', '--noconfirm', '--clean', '--log-level', 'WARN'],
        cwd=build_dir, check=False, capture=True)

    helper_exe = os.path.join(build_dir, 'dist', 'type_helper', 'type_helper.exe')
    if not os.path.exists(helper_exe):
        # PyInstaller 6.x COLLECT bug 兜底
        wp_helper = os.path.join(build_dir, 'build', 'type_helper', 'type_helper.exe')
        if os.path.exists(wp_helper):
            os.makedirs(os.path.dirname(helper_exe), exist_ok=True)
            shutil.copy2(wp_helper, helper_exe)
            print(f"  [FIX] type_helper.exe recovered from workpath")
        else:
            print(f"[WARN] type_helper.exe not found, RPA will not work in production!")
            if r.stderr:
                err_lines = r.stderr.strip().split('\n')
                for line in err_lines[-5:]:
                    if line.strip():
                        print(f"        {line.strip()[:150]}")
    else:
        print(f"  [OK] {helper_exe}")
        # 复制 .pyd 到 type_helper dist
        copy_pyd_to_dist(build_dir, os.path.join(build_dir, 'dist', 'type_helper'))

    return exe


def obfuscate_frontend_js(dist_dir):
    """Layer 8: 前端 JS 压缩混淆（terser 压缩 + 变量名缩短）"""
    print("\n[5.7/6] Obfuscating frontend JS...")
    obf_script = os.path.join(PYTHON_DIR, 'obfuscate_frontend_js.py')
    if not os.path.isfile(obf_script):
        print("  [SKIP] obfuscate_frontend_js.py not found")
        return
    r = run([PYTHON_EXE, obf_script, dist_dir], check=False, capture=True)
    if r.stdout:
        for line in r.stdout.split('\n'):
            line = line.strip()
            if line and ('processing' in line.lower() or 'ok' in line.lower()
                         or 'skip' in line.lower() or 'fail' in line.lower()
                         or 'using' in line.lower() or '===' in line):
                print(f"  {line}")
    if 'skip' in (r.stdout or '').lower():
        print("  [WARN] JS obfuscation was SKIPPED — install terser: npm install terser --save-dev")
    if 'fail' in (r.stdout or '').lower():
        print("  [WARN] JS obfuscation FAILED — frontend JS will be shipped as plaintext")


def cleanup_third_party_py(dist_dir):
    """Layer 7: 清理第三方库 .py 源码和业务占位 .py（防止反编译参考）"""
    print("\n[5.5/6] Cleaning third-party .py source files...")
    cleanup_script = os.path.join(PYTHON_DIR, 'cleanup_third_party_py.py')
    if not os.path.isfile(cleanup_script):
        print("  [SKIP] cleanup_third_party_py.py not found")
        return
    # dist_dir 是 build_dir 下的 dist 路径
    r = run([PYTHON_EXE, cleanup_script, dist_dir], check=False, capture=True)
    if r.stdout:
        for line in r.stdout.split('\n'):
            line = line.strip()
            if line and ('removed' in line.lower() or 'kept' in line.lower()
                         or 'cleaning' in line.lower() or 'summary' in line.lower()
                         or 'total' in line.lower() or '===' in line):
                print(f"  {line}")


def generate_integrity(exe_path, build_dir):
    """Layer 4+5: 完整性校验 — 覆盖 main.exe + 所有业务 .pyd 模块"""
    print("\n[6/6] Generating integrity check...")

    # 收集所有需要校验的文件
    # 格式: SHA-256|文件大小|相对路径（相对于 main.exe 所在目录）
    entries = []

    # 1. main.exe 本身
    h = hashlib.sha256(open(exe_path, 'rb').read()).hexdigest()
    s = os.path.getsize(exe_path)
    entries.append(f"{h}|{s}|main.exe")
    print(f"  main.exe: {h[:16]}... ({s} bytes)")

    # 2. 所有业务 .pyd 文件（在 dist/_internal/ 下）
    internal_dir = os.path.join(os.path.dirname(exe_path), '_internal')
    if os.path.isdir(internal_dir):
        for mod_rel in ALL_MODULES:
            mod_name = mod_rel[:-3].replace("/", ".")
            parts = mod_rel[:-3].split("/")
            basename = parts[-1]

            # 在 internal_dir 下查找对应的 .pyd
            target_dir = os.path.join(internal_dir, *parts[:-1]) if len(parts) > 1 else internal_dir
            if not os.path.isdir(target_dir):
                continue

            pyd_found = None
            for f in os.listdir(target_dir):
                if f.endswith(".pyd") and f.startswith(basename):
                    pyd_found = os.path.join(target_dir, f)
                    break

            if pyd_found:
                rel_path = os.path.relpath(pyd_found, os.path.dirname(exe_path))
                ph = hashlib.sha256(open(pyd_found, 'rb').read()).hexdigest()
                ps = os.path.getsize(pyd_found)
                # 统一路径分隔符为 /
                rel_path = rel_path.replace(os.sep, '/')
                entries.append(f"{ph}|{ps}|{rel_path}")
                print(f"  {rel_path}: {ph[:16]}... ({ps} bytes)")

    # 3. 前端关键文件（防篡改）
    # auth_client.enc — 加密后的前端授权 JS
    frontend_extra_files = [
        ("_internal/frontend/auth_client.enc", "auth_client.enc (encrypted)"),
        ("_internal/frontend/index.html", "index.html"),
    ]
    for rel, label in frontend_extra_files:
        fp = os.path.join(os.path.dirname(exe_path), rel)
        if os.path.isfile(fp):
            fh = hashlib.sha256(open(fp, 'rb').read()).hexdigest()
            fs = os.path.getsize(fp)
            entries.append(f"{fh}|{fs}|{rel}")
            print(f"  {rel}: {fh[:16]}... ({fs} bytes)")
        else:
            print(f"  [WARN] {rel} not found, skipping ({label})")

    # 4. app.asar（Electron 主程序，已有独立校验但也加入统一管理）
    # app.asar 在 resources/ 目录，与 main.exe 同级或上级
    # 注意：app.asar 已有 electron/main.js 的独立校验（app.asar.lc_intg），
    # 这里不做重复校验，因为 electron 层已覆盖

    # 5. 清理 _internal/ 下可能残留的旧 .lc_intg（防止覆盖外层正确文件）
    internal_intg = os.path.join(internal_dir, '.lc_intg') if os.path.isdir(internal_dir) else None
    if internal_intg and os.path.isfile(internal_intg):
        os.remove(internal_intg)
        print(f"  [CLEAN] removed stale .lc_intg in _internal/")

    # 4. 写入校验文件
    exe_dir = os.path.dirname(exe_path)
    chk = os.path.join(exe_dir, '.lc_intg')
    with open(chk, 'w', encoding='utf-8') as f:
        for entry in entries:
            f.write(entry + '\n')

    # 5. 自检验证：确认写入的格式正确（每行 3 段）
    with open(chk, 'r', encoding='utf-8') as f:
        content = f.read()
    lines = [l.strip() for l in content.strip().split('\n') if l.strip()]
    ok = True
    for i, line in enumerate(lines):
        parts = line.split('|')
        if len(parts) != 3:
            print(f"  [ERROR] .lc_intg line {i+1} has {len(parts)} fields (expected 3): {line[:60]}...")
            ok = False
    if not ok:
        print(f"  [FATAL] .lc_intg validation failed! Check generate_integrity() logic.")
        os.remove(chk)
        sys.exit(1)

    print(f"  [OK] .lc_intg generated & verified ({len(entries)} files)")
    print(f"  first entry: {lines[0][:60]}...")
    return chk


def copy_output(build_dir):
    print("\n[6/6] Copying output...")
    # 复制 main 后端
    src = os.path.join(build_dir, 'dist', 'linyuanclaw_backend')
    dst = os.path.join(PYTHON_DIR, 'dist', 'linyuanclaw_backend')
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    print(f"  [OK] {dst}")

    # 复制 type_helper
    helper_src = os.path.join(build_dir, 'dist', 'type_helper')
    helper_dst = os.path.join(PYTHON_DIR, 'dist', 'type_helper')
    if os.path.exists(helper_src):
        if os.path.exists(helper_dst):
            shutil.rmtree(helper_dst)
        shutil.copytree(helper_src, helper_dst)
        print(f"  [OK] {helper_dst}")
    else:
        print(f"  [WARN] type_helper not found")


def main():
    print("=" * 60)
    print("  LinYuanClaw - Secure Build v1.0.0")
    print("  Cython(.pyd) + PyInstaller + Anti-Debug")
    print("=" * 60)

    vcvarsall = check_deps()

    build_dir = os.path.join(PROJECT_ROOT, "_secure_build_v2")

    try:
        prepare_build_dir(build_dir)
        remaining = cython_compile(build_dir, vcvarsall)
        if remaining:
            print(f"\n  [FATAL] Cython failed for {len(remaining)} modules — ALL must succeed!")
            for m in remaining:
                print(f"    FAILED: {m}")
            sys.exit(1)
        exe = pyinstaller_build(build_dir)
        # 清理第三方库 .py 源码（在 copy_output 之前，清理 build_dir/dist 的产物）
        cleanup_third_party_py(os.path.join(build_dir, 'dist'))
        # 混淆前端 JS（压缩 + 变量名缩短 + AES-256-GCM 加密 → 生成 auth_client.enc）
        # 注意：必须在 generate_integrity 之前执行，否则 .lc_intg 无法覆盖 .enc 和混淆后的 index.html
        obfuscate_frontend_js(os.path.join(build_dir, 'dist'))
        # 完整性校验（覆盖 exe + .pyd + auth_client.enc + index.html，必须在混淆之后）
        generate_integrity(exe, build_dir)
        copy_output(build_dir)
    finally:
        if os.path.exists(build_dir):
            import glob
            pyds = glob.glob(os.path.join(build_dir, "**/*.pyd"), recursive=True)
            source_pyds = [p for p in pyds if 'dist' not in p and '_internal' not in p and '__pycache__' not in p]
            if len(source_pyds) > 0:
                print(f"\n  [VERIFY] .pyd: {len(source_pyds)} modules compiled")
            shutil.rmtree(build_dir, ignore_errors=True)

    print()
    print("=" * 60)
    print("  BUILD COMPLETE")
    print("  Protections:")
    print("    [1] Cython native compilation (.pyd machine code)")
    print("    [2] PyInstaller packaging (compiled exe)")
    print("    [3] Anti-debug (3 methods)")
    print("    [4] SHA-256 integrity check (multi-file, startup)")
    print("    [5] Runtime tamper detection (5min cycle)")
    print("    [6] Third-party .py cleanup (anti-reverse-engineering)")
    print("    [7] Frontend JS obfuscation (terser compress + mangle)")
    print("    [8] Frontend JS AES-256-GCM encryption (auth_client.enc)")
    print("    [9] Backend license signing (no client-side secrets)")
    print("    [10] API token middleware (production only)")
    print("=" * 60)


if __name__ == '__main__':
    main()
