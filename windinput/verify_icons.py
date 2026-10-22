#!/usr/bin/env python3
"""Verify injected icons using get_memory_mapped_image (most reliable)."""
import os
import sys
import struct

from PIL import Image
import pefile

BASE_DIR = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
WINDINPUT = os.path.join(BASE_DIR, "windinput")

TARGETS = [
    ("wind_input.exe", "wind_input_exe_verify.png"),
    ("wind_portable.exe", "wind_portable_exe_verify.png"),
    ("wind_tsf.dll", "wind_tsf_dll_verify.png"),
    ("wind_tsf_x86.dll", "wind_tsf_x86_dll_verify.png"),
]


def extract_largest_icon(pe_path):
    pe = pefile.PE(pe_path)
    mm = pe.get_memory_mapped_image()

    # Find RT_GROUP_ICON
    group_rva = None
    group_size = None
    for entry_type in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if entry_type.id == pefile.RESOURCE_TYPE['RT_GROUP_ICON']:
            for entry in entry_type.directory.entries:
                for de in entry.directory.entries:
                    # Get offset and size from struct fields by name inspection
                    s = de.struct
                    group_rva = s.OffsetToData  # This is RVA
                    break
            break

    if group_rva is None:
        pe.close()
        return None, "No RT_GROUP_ICON"

    # Read GROUP_ICON data from memory-mapped image
    # Need to find the actual size - parse from directory entries
    for entry_type in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if entry_type.id == pefile.RESOURCE_TYPE['RT_GROUP_ICON']:
            for entry in entry_type.directory.entries:
                for de in entry.directory.entries:
                    # Get size from data attribute length
                    try:
                        d = de.data
                        group_data = bytes(d)
                        group_size = len(group_data)
                    except:
                        # Fallback: read from mm image with reasonable max
                        group_size = 256
                    break
            break
            break

    # Use memory-mapped image at the RVA
    group_data = mm[group_rva:group_rva + group_size]

    count = struct.unpack_from('<H', group_data, 0)[0]
    entries = []
    for i in range(count):
        off = 2 + i * 14
        w, h, c, r, planes, bpp, sz = struct.unpack_from('<BBBBHHI', group_data, off)
        entries.append((w or 256, h or 256, planes, bpp, sz, i + 1))

    entries.sort(key=lambda e: e[0] * e[1], reverse=True)
    best = entries[0]
    best_id = best[5]
    print(f"  Largest: {best[0]}x{best[1]}, id={best_id}")

    # Find RT_ICON RVA for best_id
    icon_rva = None
    icon_size = best[3]  # fallback: use entry size hint

    for entry_type in pe.DIRECTORY_RESOURCE.entries:
        if entry_type.id == pefile.RESOURCE_TYPE['RT_ICON']:
            for entry in entry_type.directory.entries:
                eid = entry.id if isinstance(entry.id, int) else 0
                if isinstance(eid, bytes):
                    eid = int.from_bytes(eid, 'little')
                if eid == best_id:
                    for de in entry.directory.entries:
                        icon_rva = de.struct.OffsetToData
                        # Try to get real size
                        try:
                            d = de.data
                            icon_size = len(bytes(d))
                        except:
                            pass
                        break
                    break
            if icon_rva:
                break

    pe.close()

    if icon_rva is None:
        return None, f"No RT_ICON id={best_id}"

    # Read icon raw data from memory-mapped image
    icon_raw = mm[icon_rva:icon_rva + icon_size]

    # Parse BMP from ICO container
    bi_size = struct.unpack_from('<I', icon_raw, 0)[0]
    bmp_w = struct.unpack_from('<i', icon_raw, 4)[0]
    bmp_h = struct.unpack_from('<i', icon_raw, 8)[0]
    bpp = struct.unpack_from('<H', icon_raw, 14)[0]
    actual_h = abs(bmp_h) // 2

    pixel_offset = bi_size

    if bpp == 32:
        img_bytes = bytearray()
        row_size = bmp_w * 4
        for y in range(actual_h - 1, -1, -1):
            row_start = pixel_offset + y * row_size
            for x in range(bmp_w):
                b = icon_raw[row_start + x * 4]
                g = icon_raw[row_start + x * 4 + 1]
                r = icon_raw[row_start + x * 4 + 2]
                a = icon_raw[row_start + x * 4 + 3]
                img_bytes.extend([r, g, b, a])
        img = Image.frombytes('RGBA', (bmp_w, actual_h), bytes(img_bytes))
        return img, "OK"

    return None, f"Unexpected bpp={bpp}"


def main():
    print("=" * 50)
    print("  Icon Verification")
    print("=" * 50)

    for filename, outname in TARGETS:
        path = os.path.join(WINDINPUT, filename)
        outpath = os.path.join(WINDINPUT, outname)
        print(f"\n{filename}:")

        try:
            img, status = extract_largest_icon(path)
            if img:
                img.save(outpath, 'PNG')
                print(f"  ✓ {outname} ({img.size[0]}x{img.size[1]}) [{status}]")
            else:
                print(f"  ✗ {status}")
        except Exception as e:
            print(f"  ✗ {e}")
            import traceback
            traceback.print_exc()


if __name__ == '__main__':
    main()
