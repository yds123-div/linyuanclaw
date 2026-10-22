# -*- coding: utf-8 -*-
"""
LinYuanClaw - app.asar 完整性哈希生成脚本
用途: electron-builder 打包完成后，生成 app.asar.lc_intg
调用: 由 build.bat 在 electron-builder 成功后自动调用
格式: SHA-256|文件大小|app.asar
"""
import os, sys, hashlib, glob

ELECTRON_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(ELECTRON_DIR, 'dist')

# 相对 dist/ 的 asar 路径
ASAR_TARGETS = [
    r'win-unpacked\resources\app.asar',
]

def main():
    print()
    print('=' * 50)
    print('  Generating app.asar integrity hashes')
    print('=' * 50)

    ok = 0
    for rel in ASAR_TARGETS:
        asar_path = os.path.join(DIST_DIR, rel)
        if not os.path.isfile(asar_path):
            print(f'  [SKIP] {rel} not found')
            continue

        # 计算 SHA-256
        sha256 = hashlib.sha256(open(asar_path, 'rb').read()).hexdigest()
        size = os.path.getsize(asar_path)

        # 写入 .lc_intg
        line = f'{sha256}|{size}|app.asar\n'
        intg_path = asar_path + '.lc_intg'
        with open(intg_path, 'w', encoding='utf-8') as f:
            f.write(line)

        print(f'  [OK] {rel}.lc_intg')
        print(f'       SHA-256: {sha256[:32]}...')
        print(f'       Size: {size} bytes')
        ok += 1

    print()
    print(f'  {ok} hash file(s) generated')
    print()

if __name__ == '__main__':
    main()
