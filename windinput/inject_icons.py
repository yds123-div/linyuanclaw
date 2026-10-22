#!/usr/bin/env python3
"""
Inject new LC logo icons into WindInput PE files using Win32 API.
Uses properly-typed ctypes bindings for UpdateResource family.
"""

import os
import sys
import struct
import io
import ctypes
from ctypes import wintypes

from PIL import Image

# --- Paths ---
BASE_DIR = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
SRC_ICON_PNG = os.path.join(BASE_DIR, "electron", "assets", "icon.png")

TARGET_FILES = [
    os.path.join(BASE_DIR, "windinput", "wind_input.exe"),
    os.path.join(BASE_DIR, "windinput", "wind_portable.exe"),
    os.path.join(BASE_DIR, "windinput", "wind_tsf.dll"),
    os.path.join(BASE_DIR, "windinput", "wind_tsf_x86.dll"),
]

ICON_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40),
              (48, 48), (64, 64), (128, 128), (256, 256)]

# Win32 resource type constants (used as integer IDs in UpdateResourceW)
RT_ICON = 3
RT_GROUP_ICON = 14

# --- Win32 API with correct type signatures ---
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

kernel32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE

kernel32.UpdateResourceW.argtypes = [
    wintypes.HANDLE,   # hUpdate
    wintypes.LPCSTR,   # lpType (can be int or str)
    wintypes.LPCWSTR,  # lpName (id or name)
    wintypes.WORD,     # wLanguage
    wintypes.LPVOID,   # lpData
    wintypes.DWORD,    # cbData
]
kernel32.UpdateResourceW.restype = wintypes.BOOL

kernel32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
kernel32.EndUpdateResourceW.restype = wintypes.BOOL


def generate_ico_data_from_png(png_path, sizes):
    """Generate ICO file data from PNG source."""
    src_img = Image.open(png_path).convert("RGBA")
    icon_images = []

    for w, h in sizes:
        resized = src_img.resize((w, h), Image.LANCZOS)
        bmp_data = resize_to_ico_bmp(resized)
        icon_images.append((w, h, bmp_data))

    ico = io.BytesIO()
    ico.write(struct.pack('<HHH', 0, 1, len(icon_images)))

    header_size = 6
    dir_entry_size = 16
    data_offset = header_size + dir_entry_size * len(icon_images)

    entries = []
    for i, (w, h, bmp) in enumerate(icon_images):
        width = w if w < 256 else 0
        height = h if h < 256 else 0
        entry = struct.pack('<BBBBHHI', width, height, 0, 0, 1, 32, len(bmp))
        entries.append((entry, bmp))

    for entry, _ in entries:
        ico.write(entry)

    for _, bmp in entries:
        ico.write(bmp)

    return ico.getvalue()


def resize_to_ico_bmp(rgba_img):
    """Convert RGBA PIL image to ICO BMP bytes (BGRA + AND mask)."""
    w, h = rgba_img.size
    bmp_height = h * 2

    bgra = bytearray()
    for y in range(h - 1, -1, -1):
        for x in range(w):
            r, g, b, a = rgba_img.getpixel((x, y))
            bgra.extend([b, g, r, a])

    and_row_size = ((w + 31) // 32) * 4
    and_mask = bytearray(and_row_size * h)

    bmi_header = struct.pack('<IiiHHIIiiII',
                             40, w, bmp_height, 1, 32, 0,
                             len(bgra) + len(and_mask),
                             0, 0, 0, 0)
    return bmi_header + bytes(bgra) + bytes(and_mask)


def parse_ico_data(ico_data):
    """Parse ICO into group directory + icon dict. Returns (group_bytes, {id: bytes})."""
    _, typ, count = struct.unpack_from('<HHH', ico_data, 0)

    # Read ICO directory entries (16 bytes each)
    dir_entries = []
    for i in range(count):
        off = 6 + i * 16
        w, h, colors, reserved, planes, bpp, img_size = struct.unpack_from('<BBBBHHI', ico_data, off)
        dir_entries.append((w, h, colors, reserved, planes, bpp, img_size))

    # Read image data
    data_start = 6 + 16 * count
    icon_datas = {}
    dpos = data_start
    for i in range(count):
        img_size = dir_entries[i][6]
        icon_datas[i + 1] = ico_data[dpos:dpos + img_size]
        dpos += img_size

    # Build GRPICONDIRENTRY group (14-byte non-standard format)
    group_dir = io.BytesIO()
    group_dir.write(struct.pack('<H', count))
    for i, (w, h, colors, reserved, planes, bpp, img_size) in enumerate(dir_entries):
        width = w if w < 256 else 0
        height = h if h < 256 else 0
        group_dir.write(struct.pack('<BBBBHHI',
                                    width, height, colors,
                                    reserved, planes, bpp,
                                    img_size))

    return group_dir.getvalue(), icon_datas


def inject_icon_win32(pe_path, ico_data):
    """Use Win32 UpdateResource API to replace icons."""
    print(f"\n{'='*60}")
    print(f"Processing: {os.path.basename(pe_path)}")
    print(f"{'='*60}")

    group_icon_data, rt_icons = parse_ico_data(ico_data)

    # Begin update
    hUpdate = kernel32.BeginUpdateResourceW(pe_path, False)
    if not hUpdate:
        err = ctypes.get_last_error()
        print(f"  ✗ BeginUpdateResourceW failed (err={err})")
        return False

    success_count = 0

    # MAKEINTRESOURCE: cast integer resource ID to pointer type
    # For UpdateResourceW: lpType (LPCSTR) and lpName (LPCWSTR) both accept
    # numeric IDs via MAKEINTRESOURCE = (LPWSTR)(UINT_PTR)id
    def MAKEINTRESOURCE_A(id_val):
        """Cast int to LPCSTR for lpType (numeric resource type)."""
        return ctypes.cast(ctypes.c_void_p(id_val), ctypes.c_char_p)

    def MAKEINTRESOURCE_W(id_val):
        """Cast int to LPCWSTR for lpName (numeric resource name)."""
        return ctypes.cast(ctypes.c_void_p(id_val), ctypes.c_wchar_p)

    # Update RT_GROUP_ICON (type=14, name=id=1)
    group_buf = ctypes.create_string_buffer(group_icon_data, len(group_icon_data))
    result = kernel32.UpdateResourceW(
        hUpdate,
        MAKEINTRESOURCE_A(RT_GROUP_ICON),  # type = 14
        MAKEINTRESOURCE_W(1),               # name = id 1
        0,  # wLanguage (neutral)
        group_buf,
        len(group_icon_data)
    )
    err = ctypes.get_last_error()
    if result:
        success_count += 1
        print(f"  ✓ Updated RT_GROUP_ICON ({len(group_icon_data)} bytes)")
    else:
        print(f"  ! RT_GROUP_ICON failed (error={err})")

    # Replace each RT_ICON
    for icon_id, icon_data in sorted(rt_icons.items()):
        icon_buf = ctypes.create_string_buffer(icon_data, len(icon_data))
        result = kernel32.UpdateResourceW(
            hUpdate,
            MAKEINTRESOURCE_A(RT_ICON),     # type = 3
            MAKEINTRESOURCE_W(icon_id),       # name = icon id
            0,
            icon_buf,
            len(icon_data)
        )
        if result:
            success_count += 1
        else:
            err = ctypes.get_last_error()
            if err != 0:
                print(f"  ! RT_ICON id={icon_id} error={err}")

    print(f"  ✓ Total {success_count} resource(s) updated")

    # Commit
    result = kernel32.EndUpdateResourceW(hUpdate, False)
    if not result:
        err = ctypes.get_last_error()
        print(f"  ✗ EndUpdateResourceW failed (error={err})")
        return False

    print(f"  ✓ File written successfully")
    return True


def main():
    print("=" * 60)
    print("  LC Logo Icon Injector (Win32 API v2)")
    print("=" * 60)

    if not os.path.exists(SRC_ICON_PNG):
        print(f"ERROR: Source icon not found: {SRC_ICON_PNG}")
        sys.exit(1)

    print(f"\nSource: {SRC_ICON_PNG}")
    print("Generating multi-size ICO...")
    ico_data = generate_ico_data_from_png(SRC_ICON_PNG, ICON_SIZES)
    _, rt_icons = parse_ico_data(ico_data)
    print(f"ICO: {len(ico_data)} bytes, {len(rt_icons)} icon sizes")

    results = []
    for target in TARGET_FILES:
        if not os.path.exists(target):
            print(f"\nSKIP: {target} not found")
            results.append((target, False, "Not found"))
            continue

        try:
            ok = inject_icon_win32(target, ico_data)
            results.append((target, ok, "OK" if ok else "Failed"))
        except Exception as e:
            print(f"ERROR: {e}")
            import traceback
            traceback.print_exc()
            results.append((target, False, str(e)))

    print("\n" + "=" * 60)
    print("  SUMMARY")
    print("=" * 60)
    all_ok = True
    for path, ok, msg in results:
        status = "✓ OK" if ok else f"✗ {msg}"
        print(f"  {os.path.basename(path):30s} {status}")
        if not ok:
            all_ok = False

    return 0 if all_ok else 1


if __name__ == '__main__':
    sys.exit(main())
