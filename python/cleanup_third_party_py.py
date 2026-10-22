# -*- coding: utf-8 -*-
"""
LinYuanClaw - PyInstaller 产物清理脚本
用途: 打包完成后，删除 _internal/ 中的第三方库 .py 源码文件和业务占位 .py
位置: 放在 python/ 目录下，由 build_secure.py 在 copy_output 之前调用

安全性说明:
  - 只删除 .py 文件，不删 .pyd / .pyc / .dll / .so / 数据文件
  - 运行时 Python 优先加载 .pyd，.py 完全不会被读取
  - 删除后软件功能不受任何影响
  - 每次打包都会重新生成产物，删除操作不影响下次构建

被清理的文件分两类:
  1. 第三方库 .py 源码 (numpy, onnxruntime, sqlalchemy 等 1730+ 个)
     - 这些库已有 .pyd/.dll 二进制文件，.py 源码纯多余
  2. 业务模块占位 .py (Cython 编译后替换为 "# placeholder\n" 的文件)
     - 对应的 .pyd 已存在，占位 .py 也没有任何作用
"""
import os
import sys


# ====== 业务模块占位符特征（Cython 编译后替换的内容） ======
PLACEHOLDER_SIGNS = ("# placeholder", "# placeholder\n", "# placeholder\r\n")


def is_placeholder_py(filepath):
    """检查是否是 Cython 编译后留下的占位 .py 文件"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read(64).strip()
        return content in PLACEHOLDER_SIGNS
    except Exception:
        return False


def cleanup_internal(internal_dir):
    """清理 _internal/ 目录中的无用 .py 文件"""
    if not os.path.isdir(internal_dir):
        print(f"  [SKIP] {internal_dir} not found")
        return 0, 0, 0

    removed_third_party = 0
    removed_placeholder = 0
    kept = 0

    for root, dirs, files in os.walk(internal_dir):
        # 跳过 PyInstaller 的 metadata 目录
        dirs[:] = [d for d in dirs if d not in (
            "__pycache__", ".dist-info", ".egg-info"
        )]

        for fname in files:
            if not fname.endswith(".py"):
                continue

            fpath = os.path.join(root, fname)

            # 检查同目录下是否存在对应的 .pyd 文件
            stem = os.path.splitext(fname)[0]
            has_pyd = any(
                f.startswith(stem) and f.endswith(".pyd")
                for f in os.listdir(root)
            )

            if has_pyd:
                # 有 .pyd 的情况：无论是否是占位文件，.py 都没用
                if is_placeholder_py(fpath):
                    removed_placeholder += 1
                else:
                    removed_third_party += 1

                os.remove(fpath)
            else:
                # 没有 .pyd：检查是否是占位文件（不应该出现，但以防万一）
                if is_placeholder_py(fpath):
                    os.remove(fpath)
                    removed_placeholder += 1
                else:
                    kept += 1

    return removed_third_party, removed_placeholder, kept


def cleanup_dist(dist_dir):
    """清理 dist 目录下所有子项目（linyuanclaw_backend, type_helper 等）"""
    total_third_party = 0
    total_placeholder = 0
    total_kept = 0

    if not os.path.isdir(dist_dir):
        print(f"  [SKIP] {dist_dir} not found")
        return

    for entry in os.listdir(dist_dir):
        entry_path = os.path.join(dist_dir, entry)
        internal = os.path.join(entry_path, "_internal")
        if os.path.isdir(internal):
            print(f"  Cleaning: {entry}/_internal/")
            tp, ph, kp = cleanup_internal(internal)
            total_third_party += tp
            total_placeholder += ph
            total_kept += kp

    print(f"  --- Summary ---")
    print(f"  Third-party .py removed: {total_third_party}")
    print(f"  Placeholder .py removed: {total_placeholder}")
    print(f"  .py kept (no .pyd backup): {total_kept}")
    print(f"  Total .py removed: {total_third_party + total_placeholder}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python cleanup_third_party_py.py <dist_dir>")
        print("  Example: python cleanup_third_party_py.py dist")
        sys.exit(1)

    dist_dir = os.path.abspath(sys.argv[1])
    print("=" * 50)
    print("  LinYuanClaw - Cleanup Third-Party .py Files")
    print("=" * 50)
    cleanup_dist(dist_dir)
    print("=" * 50)
