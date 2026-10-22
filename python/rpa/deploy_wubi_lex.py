# -*- coding: utf-8 -*-
"""
Microsoft Wubi ChsWubi.lex Code Table Generator & Deployer
============================================================

Generates a Microsoft Wubi compatible ChsWubi.lex file from cof86 open-source
code table (MIT License) and deploys it to the Windows system.

Code table data: cof86 (MIT) - https://github.com/limaofu/cof86
Binary format ref:  wubi-lex (MIT) - https://github.com/aardio/wubi-lex

Usage:
  python deploy_wubi_lex.py              # Download, generate, and deploy
  python deploy_wubi_lex.py --generate    # Only generate .lex file
  python deploy_wubi_lex.py --deploy      # Deploy previously generated file

License: MIT License
"""

import json
import os
import ssl
import struct
import sys
import subprocess
import shutil
import urllib.request

def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl._create_unverified_context()

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

# ===== 配置 =====
LEX_SYSTEM_PATH = r'C:\Windows\InputMethod\CHS\ChsWubi.lex'
LEX_BACKUP_PATH = r'C:\Windows\InputMethod\CHS\ChsWubi.lex.bak'
CANDIDATES_OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wubi_candidates.json')

# cof86 码表 URL 列表
COF86_BASE_URL = 'https://raw.githubusercontent.com/limaofu/cof86/master/'
DICT_FILES = [
    'cof86_base.dict.yaml',
    'cof86_cap.dict.yaml',
    'cof86_cjk_b.dict.yaml',
    'cof86_cjk_c.dict.yaml',
    'cof86_cjk_d.dict.yaml',
    'cof86_cjk_e.dict.yaml',
    'cof86_cjk_f.dict.yaml',
    'cof86_cjk_g.dict.yaml',
    'cof86_cjk_compat.dict.yaml',
    'cof86_cjk_compat_ext.dict.yaml',
]

# ===== 汉字频率表 =====
# 基于 cof86_base.dict.yaml 的字频权重排序，与 .lex 数据源完全一致
# 格式：{字: 排名}，排名越小越常用（1=最常用）
_FREQ_TABLE = None  # 懒加载
_FREQ_TABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'char_freq_rank.json')


def _load_freq_table():
    """加载汉字频率排名表。返回 {字: 排名}，排名从1开始，1=最常用。"""
    global _FREQ_TABLE
    if _FREQ_TABLE is not None:
        return _FREQ_TABLE

    if os.path.isfile(_FREQ_TABLE_PATH):
        try:
            with open(_FREQ_TABLE_PATH, 'r', encoding='utf-8') as f:
                _FREQ_TABLE = json.load(f)
            print(f"  Loaded freq table: {len(_FREQ_TABLE)} chars")
            return _FREQ_TABLE
        except Exception as e:
            print(f"  [WARN] Failed to load freq table: {e}")

    # 没有频率表时，按 Unicode 码点估算（码点越小越常用的大致规律）
    _FREQ_TABLE = {}
    for cp in range(0x4e00, 0x9fff):
        _FREQ_TABLE[chr(cp)] = 6763 + (cp - 0x4e00) // 50
    print(f"  Using estimated freq table (no char_freq_rank.json)")
    return _FREQ_TABLE


def _get_freq_rank(char):
    """获取汉字的频率排名。排名越小越常用。不在表中的字返回 99999。"""
    ft = _load_freq_table()
    if char in ft:
        return ft[char]
    # CJK 扩展区，非常罕见
    return 99999


def _compute_weight(word, raw_w):
    """计算最终权重：频率权重 × 0.7 + cof86原始权重 × 0.3

    核心逻辑：常用字（频率排名靠前）权重大幅拉高，确保排在候选列表前面。
    cof86 原始权重作为辅助，用于区分同频率段内的字。

    微软五笔 .lex 权重范围：1000-65535，值越大排越前。
    """
    import math

    # 频率权重：排名1→60000，排名100→50000，排名1000→30000，排名99999→5000
    freq_rank = _get_freq_rank(word)
    if freq_rank <= 500:
        freq_w = 60000 - freq_rank * 10  # 59500~55000
    elif freq_rank <= 3000:
        freq_w = 50000 - (freq_rank - 500) * 10  # 47000~27000
    elif freq_rank <= 6763:
        freq_w = 25000 - (freq_rank - 3000) * 3  # 18400~15100
    elif freq_rank <= 11000:
        freq_w = 15000 - (freq_rank - 6763) * 2  # 15000~8474
    else:
        freq_w = 5000  # 罕见字

    # cof86 原始权重归一化
    if raw_w > 0:
        log_w = int(8000 + min(math.log(raw_w + 1) * 800, 20000))
    else:
        log_w = 10000

    # 混合权重：频率主导
    w = int(freq_w * 0.7 + log_w * 0.3)
    return min(max(w, 1000), 65535)


def download_cof86():
    """下载 cof86 码表并解析为 {code: [word, word, ...]} 格式"""
    output_map = {}  # {code: [word, word, ...]}
    code_weight = {}  # {code: {word: weight}}
    input_codes = []

    for name in DICT_FILES:
        url = COF86_BASE_URL + name
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            resp = urllib.request.urlopen(req, timeout=30, context=_ssl_ctx())
            data = resp.read().decode('utf-8')
        except Exception as e:
            print(f"  [SKIP] {name}: {e}")
            continue

        in_data = False
        for line in data.split('\n'):
            line = line.strip()
            if not in_data:
                if line == '---' or line.startswith('columns'):
                    in_data = True
                continue
            if not line or line.startswith('#'):
                continue

            parts = line.split('\t')
            if len(parts) >= 2:
                text, code = parts[0], parts[1]
                if not code:
                    continue
                weight = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0

                # 收集所有条目（单字+词组）
                if code not in output_map:
                    output_map[code] = [text]
                    input_codes.append(code)
                    code_weight[code] = {text: weight}
                else:
                    output_map[code].append(text)
                    code_weight[code][text] = weight

    print(f"  Downloaded {len(input_codes):,} codes")
    return input_codes, output_map, code_weight


def build_lex(input_codes, output_map, code_weight, output_path):
    """生成 ChsWubi.lex 二进制文件 + wubi_candidates.json 候选排序列表

    两个输出使用完全相同的权重公式和排序逻辑，确保候选顺序一致。
    """
    # 只保留纯小写字母编码（微软五笔标准）
    input_codes = [c for c in input_codes if c and all(ch.islower() for ch in c) and len(c) <= 4]

    # 排序编码
    input_codes = sorted(input_codes)

    # 构建候选排序表（与 .lex 完全一致的排序）
    candidates_map = {}  # {code: [word1, word2, ...]} 按权重降序

    # 构建表数据
    table_data = bytearray()
    alpha_base = ord('a') - 1
    prev_alpha = alpha_base
    alpha_index = {}

    for code in input_codes:
        # 更新字母索引
        while prev_alpha < ord(code[0]):
            prev_alpha += 1
            alpha_index[prev_alpha - alpha_base] = len(table_data)

        words = output_map[code]
        weights = code_weight.get(code, {})
        code_utf16 = code.encode('utf-16-le')

        # 先计算所有字的权重，按权重降序排列
        word_weight_pairs = []
        for word in words:
            raw_w = weights.get(word, 0)
            w = _compute_weight(word, raw_w)
            word_weight_pairs.append((word, w))

        # 按权重降序排列（权重高的在前 = 越常用越靠前）
        word_weight_pairs.sort(key=lambda x: -x[1])

        # 记录候选排序列表
        candidates_map[code] = [word for word, _ in word_weight_pairs]

        # 按排序后的顺序写入 .lex
        prev_weight = 0
        for word, w in word_weight_pairs:
            word_utf16 = word.encode('utf-16-le')

            length = 16 + len(word_utf16)
            code_length = len(code_utf16) // 2

            # 写入记录
            record = struct.pack('<HHH', length, w, code_length)
            # code[4] = 8 bytes (UTF-16LE padded to 8)
            code_padded = code_utf16[:8].ljust(8, b'\x00')
            # text
            text_bytes = word_utf16
            # ends
            ends = b'\x00\x00'

            table_data.extend(record)
            table_data.extend(code_padded)
            table_data.extend(text_bytes)
            table_data.extend(ends)

    # 补全剩余字母的索引
    while prev_alpha < ord('z'):
        prev_alpha += 1
        alpha_index[prev_alpha - alpha_base] = len(table_data)

    # 计算文件大小
    file_size = 0xA8 + len(table_data)

    # 构建文件
    with open(output_path, 'wb') as f:
        # Header (0x40 = 64 bytes total)
        f.write(b'imscwubi')                          # magic (8 bytes)
        f.write(struct.pack('<HH', 1, 1))             # versions (4 bytes, offset 8)
        f.write(struct.pack('<I', 0x40))              # indexOffset (4 bytes, offset 12)
        f.write(struct.pack('<I', 0xA8))              # tableOffset (4 bytes, offset 16)
        f.write(struct.pack('<I', file_size))         # fileSize (4 bytes, offset 20)
        f.write(b'\x57\xc4\xbe\x51')                  # original GUID (4 bytes, offset 24)
        f.write(b'\x00' * 36)                         # reserved (36 bytes, offset 28-63)

        # Index (26 x int32, 0x40 bytes)
        for i in range(1, 27):
            offset = alpha_index.get(i, len(table_data))
            f.write(struct.pack('<I', offset))

        # Table data
        f.write(table_data)

    actual_size = os.path.getsize(output_path)
    print(f"  Generated: {output_path}")
    print(f"  File size: {actual_size:,} bytes (expected {file_size:,})")
    print(f"  Total codes: {len(input_codes):,}")

    # 输出 wubi_candidates.json（候选排序列表）
    try:
        with open(CANDIDATES_OUTPUT, 'w', encoding='utf-8') as f:
            json.dump(candidates_map, f, ensure_ascii=False, separators=(',', ':'))
        print(f"  Candidates: {CANDIDATES_OUTPUT} ({len(candidates_map):,} codes)")
    except Exception as e:
        print(f"  [WARN] Failed to write candidates: {e}")

    return actual_size


def deploy_lex(lex_path):
    """将生成的 .lex 文件部署到系统目录"""
    if not os.path.exists(LEX_SYSTEM_PATH):
        print(f"  [ERROR] System Wubi not found: {LEX_SYSTEM_PATH}")
        return False

    # 备份原文件
    if not os.path.exists(LEX_BACKUP_PATH):
        try:
            shutil.copy2(LEX_SYSTEM_PATH, LEX_BACKUP_PATH)
            print(f"  [OK] Backed up original: {LEX_BACKUP_PATH}")
        except Exception as e:
            print(f"  [WARN] Backup failed: {e}")

    # 替换文件
    try:
        shutil.copy2(lex_path, LEX_SYSTEM_PATH)
        print(f"  [OK] Deployed to: {LEX_SYSTEM_PATH}")

        # 重启输入法服务使生效
        try:
            subprocess.run(
                ['taskkill', '/f', '/im', 'ChsIME.exe'],
                capture_output=True, timeout=5
            )
        except:
            pass

        print(f"  [OK] Microsoft Wubi code table replaced successfully!")
        print(f"  NOTE: Please switch input method to refresh (Ctrl+Space)")
        return True
    except Exception as e:
        print(f"  [ERROR] Deploy failed: {e}")
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(description='Microsoft Wubi Code Table Deployer')
    parser.add_argument('--generate', action='store_true', help='Only generate .lex file')
    parser.add_argument('--deploy', action='store_true', help='Deploy to system')
    parser.add_argument('--output', default='ChsWubi.lex', help='Output .lex file path')
    args = parser.parse_args()

    if not args.generate and not args.deploy:
        args.generate = True
        args.deploy = True

    print("=" * 55)
    print("Microsoft Wubi Code Table Deployer")
    print("Source: cof86 (MIT License)")
    print("Format: Based on wubi-lex lexFile.aardio (MIT License)")
    print("=" * 55)

    # Step 1: Download cof86
    print("\n[1/3] Downloading cof86 code tables...")
    input_codes, output_map, code_weight = download_cof86()

    if not input_codes:
        print("  [ERROR] No code data downloaded!")
        sys.exit(1)

    # Step 2: Generate .lex
    print("\n[2/3] Generating ChsWubi.lex...")
    build_lex(input_codes, output_map, code_weight, args.output)

    # Step 3: Deploy (if requested)
    if args.deploy:
        print("\n[3/3] Deploying to system...")
        deploy_lex(args.output)
    else:
        print("\n[3/3] Skipping deployment (--deploy not specified)")

    print("\n[DONE]")


if __name__ == '__main__':
    main()
