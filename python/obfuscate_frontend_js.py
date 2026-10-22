# -*- coding: utf-8 -*-
"""
LinYuanClaw - 前端 JS 混淆 + 加密预处理脚本
用途: 打包完成后，对 frontend 目录下的 JS 文件和 index.html 中的内联脚本进行压缩混淆
      然后将 auth_client.js 加密为 .enc 文件（AES-256-GCM）
位置: 由 build_secure.py 在 cleanup_third_party_py 之后调用

处理流程:
  1. auth_client.js — terser 压缩混淆（变量名缩短 + 去注释 + 压缩）
  2. auth_client.js — AES-256-GCM 加密为 auth_client.enc，删除原始 .js
  3. index.html 内联 <script> — 提取内联 JS，压缩混淆后回填
  4. 校验：解密 .enc 验证数据完整性

使用 terser 进行处理（npm install -g terser）
加密使用 cryptography 库（pip install cryptography）

注意: 此脚本操作的是 build_dir/dist 下的副本，不影响开发源码
"""
import os
import sys
import re
import subprocess
import shutil
import tempfile


def find_terser():
    """查找 terser 命令 — 依次尝试全局命令、项目本地安装"""
    # 1. 全局命令
    for cmd in ["terser", "npx terser"]:
        try:
            r = subprocess.run(
                [cmd, "--version"],
                capture_output=True, text=True, timeout=10,
                shell=True
            )
            if r.returncode == 0:
                return cmd
        except Exception:
            continue

    # 2. 项目本地安装路径（electron/node_modules/.bin/）
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(script_dir)
    local_paths = [
        os.path.join(project_root, 'electron', 'node_modules', '.bin', 'terser'),
        os.path.join(project_root, 'node_modules', '.bin', 'terser'),
    ]
    for p in local_paths:
        if os.path.isfile(p):
            return p

    return None


def obfuscate_js_content(js_code, terser_cmd):
    """用 terser 压缩混淆 JS 代码（使用临时文件方式，兼容 terser 5.x）"""
    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.js', delete=False, encoding='utf-8') as f_in:
            f_in.write(js_code)
            tmp_in = f_in.name
        tmp_out = tmp_in + '.min.js'
        r = subprocess.run(
            [terser_cmd, "--compress", "--mangle", "-o", tmp_out, tmp_in],
            capture_output=True, text=True, timeout=120,
            shell=True, encoding="utf-8",
        )
        try:
            if r.returncode == 0 and os.path.isfile(tmp_out):
                with open(tmp_out, 'r', encoding='utf-8') as f:
                    result = f.read()
                if result.strip():
                    return result, None
            return None, r.stderr.strip() if r.stderr.strip() else "terser produced no output"
        finally:
            try: os.unlink(tmp_in)
            except: pass
            try: os.unlink(tmp_out)
            except: pass
    except Exception as e:
        return None, str(e)


def process_js_file(filepath, terser_cmd):
    """处理单个 .js 文件（仅 terser 混淆，不加密）"""
    print(f"  Processing: {os.path.basename(filepath)}")
    with open(filepath, "r", encoding="utf-8") as f:
        original = f.read()

    result, err = obfuscate_js_content(original, terser_cmd)
    if result is None:
        print(f"    [FAIL] {err}")
        return False

    original_size = len(original)
    result_size = len(result)
    ratio = (1 - result_size / original_size) * 100

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(result)

    print(f"    [OK] {original_size} -> {result_size} bytes ({ratio:.1f}% smaller)")
    return True


def encrypt_auth_client(frontend_dir):
    """将 auth_client.js 加密为 auth_client.enc 并删除原始文件

    流程:
      1. 读取 terser 已混淆的 auth_client.js
      2. AES-256-GCM 加密为 .enc
      3. 验证加密文件可正确解密
      4. 删除原始 .js 文件
    """
    auth_js = os.path.join(frontend_dir, 'auth_client.js')
    enc_path = os.path.join(frontend_dir, 'auth_client.enc')

    if not os.path.isfile(auth_js):
        print("  [SKIP] auth_client.js not found, nothing to encrypt")
        return True

    print(f"  Encrypting auth_client.js -> auth_client.enc ...")

    try:
        # 确保 build_secure.py 的 build_dir 在 sys.path 中（crypto_helper 需要导入 _security_core）
        # 但此时是构建环境，_security_core 可能还没有 Cython 编译
        # 所以直接在这里实现 AES-256-GCM 加密（不依赖 crypto_helper 模块）
        import hashlib
        import hmac

        # 使用固定构建密钥（与运行时 _security_core._derive_key() 保持一致）
        # 运行时 _CORE_BUILD_HASH = os.environ.get("LC_BUILD_HASH", "") → 空字符串（生产环境无此环境变量）
        # 构建时必须使用相同的值，否则加密后的 .enc 文件在运行时无法解密
        # build_id 固定为 "dev"（与运行时默认值一致），build_hash 固定为空字符串
        build_id = "dev"
        build_hash = ""

        # 临时注入环境变量供 _security_core 使用
        os.environ["LC_BUILD_ID"] = build_id
        os.environ["LC_BUILD_HASH"] = build_hash

        # 将 build_dir 加入 sys.path 以便导入
        build_dir_candidates = [
            os.path.join(os.path.dirname(os.path.abspath(__file__)), '_secure_build_v2'),
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '_secure_build_v2'),
        ]

        # 尝试导入 crypto_helper（它依赖 _security_core）
        crypto_helper = None
        for candidate in build_dir_candidates:
            if os.path.isdir(candidate):
                candidate_internal = os.path.join(candidate)
                if candidate_internal not in sys.path:
                    sys.path.insert(0, candidate_internal)

        try:
            from core.crypto_helper import encrypt_js, decrypt_js, is_encrypted
            crypto_helper = "project"
        except ImportError:
            pass

        # 如果项目模块不可用，使用内联加密实现
        if crypto_helper is None:
            try:
                from cryptography.hazmat.primitives.ciphers.aead import AESGCM
                _has_crypto = True
            except ImportError:
                _has_crypto = False

            if not _has_crypto:
                print("  [FAIL] cryptography library not found. Install: pip install cryptography")
                return False

            # 派生密钥（与 crypto_helper._get_encryption_key 逻辑一致）
            _material = f"frontend_js:aes256_encryption:{build_id}:{build_hash}"
            _base = build_hash.encode() if build_hash else b"linyuanclaw-internal"
            key = hmac.new(_base, _material.encode(), hashlib.sha256).digest()[:32]

            _ENC_MAGIC = b"LC1\x01"

            def _inline_encrypt(plaintext_bytes):
                nonce = os.urandom(12)
                aesgcm = AESGCM(key)
                ct_and_tag = aesgcm.encrypt(nonce, plaintext_bytes, None)
                return _ENC_MAGIC + nonce + ct_and_tag

            def _inline_decrypt(ciphertext_bytes):
                if ciphertext_bytes[:4] != _ENC_MAGIC:
                    raise ValueError("bad magic")
                nonce = ciphertext_bytes[4:16]
                ct_and_tag = ciphertext_bytes[16:]
                aesgcm = AESGCM(key)
                return aesgcm.decrypt(nonce, ct_and_tag, None)

            encrypt_fn = _inline_encrypt
            decrypt_fn = _inline_decrypt
        else:
            encrypt_fn = encrypt_js
            decrypt_fn = decrypt_js

        # 读取混淆后的 JS
        with open(auth_js, 'rb') as f:
            plaintext = f.read()

        if not plaintext.strip():
            print("  [FAIL] auth_client.js is empty")
            return False

        # 加密
        encrypted = encrypt_fn(plaintext)
        enc_size = len(encrypted)
        print(f"    Encrypted: {len(plaintext)} -> {enc_size} bytes")

        # 写入 .enc
        with open(enc_path, 'wb') as f:
            f.write(encrypted)

        # 自检验证：解密确认数据完整
        try:
            with open(enc_path, 'rb') as f:
                verify_data = f.read()
            decrypted = decrypt_fn(verify_data)
            if decrypted != plaintext:
                print("  [FAIL] Verify failed: decrypted content does not match original!")
                os.remove(enc_path)
                return False
            print(f"    [VERIFY] Decryption OK ({len(decrypted)} bytes matches)")
        except Exception as e:
            print(f"  [FAIL] Verify failed: {e}")
            try: os.remove(enc_path)
            except: pass
            return False

        # 验证通过，删除原始 .js 文件
        os.remove(auth_js)
        print(f"    [OK] auth_client.js removed, auth_client.enc ready")
        return True

    except Exception as e:
        print(f"  [FAIL] Encryption error: {e}")
        # 清理失败的 .enc
        try:
            if os.path.isfile(enc_path):
                os.remove(enc_path)
        except: pass
        return False


def minify_css(css_text):
    """压缩 CSS：删除注释、多余空白和换行"""
    # 删除 CSS 注释
    css_text = re.sub(r'/\*[\s\S]*?\*/', '', css_text)
    # 删除换行和多余空白（保留必要空格）
    css_text = re.sub(r'\s*\n\s*', '', css_text)
    # 去掉 { } : ; , 前后多余空格
    css_text = re.sub(r'\s*([{}:;,])\s*', r'\1', css_text)
    # 去掉连续空格
    css_text = re.sub(r' +', ' ', css_text).strip()
    return css_text


def minify_html(html_text):
    """压缩 HTML：删除注释、多余空白"""
    original_size = len(html_text)
    # 1. 删除 HTML 注释（保留条件注释如 <!--[if IE]>，本项目无此需求，全部删除）
    html_text = re.sub(r'<!--[\s\S]*?-->', '', html_text)
    # 2. 压缩 <style> 块内容
    def compress_style(match):
        open_tag = match.group(1)
        css = match.group(2)
        close_tag = match.group(3)
        return open_tag + minify_css(css) + close_tag
    html_text = re.sub(
        r'(<style(?:\s[^>]*)?>)([\s\S]*?)(</style>)',
        compress_style, html_text, flags=re.IGNORECASE
    )
    # 3. HTML 标签间多余空白合并（不处理 <pre> 和 <textarea>）
    #    简单处理：连续空白字符替换为单个空格
    html_text = re.sub(r'[ \t]+', ' ', html_text)
    # 4. 删除标签前后独立空行
    html_text = re.sub(r'>\s+<', '><', html_text)
    return html_text, original_size


def process_index_html(html_path, terser_cmd):
    """处理 index.html：内联脚本 terser 压缩 + HTML/CSS/注释清理"""
    print(f"  Processing: index.html (inline scripts + HTML/CSS minify)")

    with open(html_path, "r", encoding="utf-8") as f:
        content = f.read()

    original_size = len(content)

    # ---- Step 1: terser 压缩内联 <script> 块 ----
    pattern = re.compile(
        r'(<script(?:\s[^>]*)?>)([\s\S]*?)(</script>)',
        re.IGNORECASE
    )

    total_original = 0
    total_result = 0
    blocks_processed = 0

    def replace_block(match):
        nonlocal total_original, total_result, blocks_processed
        open_tag = match.group(1)
        js_code = match.group(2)
        close_tag = match.group(3)

        # 跳过有 src 属性的（外部引用）
        if 'src=' in open_tag.lower():
            return match.group(0)

        # 跳过太短的脚本（可能是简单的一行配置）
        stripped = js_code.strip()
        if len(stripped) < 50:
            return match.group(0)

        result, err = obfuscate_js_content(js_code, terser_cmd)
        if result is None:
            print(f"    [SKIP] inline block failed: {err}")
            return match.group(0)

        total_original += len(js_code)
        total_result += len(result)
        blocks_processed += 1
        return open_tag + result + close_tag

    content = pattern.sub(replace_block, content)

    if total_original > 0:
        ratio = (1 - total_result / total_original) * 100
        print(f"    [JS] {blocks_processed} inline blocks: {total_original} -> {total_result} bytes ({ratio:.1f}% smaller)")

    # ---- Step 2: 压缩 HTML（删注释 + 压缩 CSS + 合并空白） ----
    content, html_original = minify_html(content)
    html_saved = html_original - len(content)
    print(f"    [HTML] comments removed, CSS minified, whitespace merged: {html_saved} bytes smaller")
    print(f"    [TOTAL] {original_size} -> {len(content)} bytes ({(1 - len(content) / original_size) * 100:.1f}% smaller)")

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(content)

    return True


def process_dist(dist_dir):
    """处理 dist 目录下所有子项目"""
    terser_cmd = find_terser()
    if not terser_cmd:
        print("  [SKIP] terser not found. Install with: npm install -g terser")
        print("         Or the obfuscation will be skipped.")
        return

    print(f"  Using terser: {terser_cmd}")

    for entry in os.listdir(dist_dir):
        entry_path = os.path.join(dist_dir, entry)
        internal = os.path.join(entry_path, '_internal')
        if not os.path.isdir(internal):
            continue

        frontend_dir = os.path.join(internal, 'frontend')
        if not os.path.isdir(frontend_dir):
            continue

        print(f"  Obfuscating: {entry}/_internal/frontend/")

        # 1. 处理 auth_client.js（terser 混淆）
        auth_js = os.path.join(frontend_dir, 'auth_client.js')
        if os.path.isfile(auth_js):
            process_js_file(auth_js, terser_cmd)

        # 2. 加密 auth_client.js -> auth_client.enc（删除原始文件）
        encrypt_auth_client(frontend_dir)

        # 3. 处理 index.html 内联脚本
        index_html = os.path.join(frontend_dir, 'index.html')
        if os.path.isfile(index_html):
            process_index_html(index_html, terser_cmd)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python obfuscate_frontend_js.py <dist_dir>")
        sys.exit(1)

    dist_dir = os.path.abspath(sys.argv[1])
    print("=" * 50)
    print("  LinYuanClaw - Frontend JS Obfuscation + Encryption")
    print("=" * 50)
    process_dist(dist_dir)
    print("=" * 50)
