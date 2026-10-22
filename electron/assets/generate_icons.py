# -*- coding: utf-8 -*-
"""生成应用图标。

本仓库不包含作者自用的品牌图标。默认生成一个中性占位图标，
让构建能直接跑通；要换成你自己的图标：

    1. 把一张 256x256 或更大的正方形 PNG 命名为 icon_source.png 放到本目录
    2. python generate_icons.py

生成的 icon.ico / icon.png / icon_<size>.png 都是构建产物，已在 .gitignore 里。
"""
import os
from PIL import Image, ImageDraw

ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(ASSETS_DIR, "icon_source.png")
SIZES = [16, 24, 32, 48, 64, 128, 256]


def placeholder(size):
    """中性占位图：圆角深色底 + 中间一个空心方框，不含任何字母或品牌元素。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    m = size * 0.06
    d.rounded_rectangle([m, m, size - m, size - m],
                        radius=size * 0.18, fill=(58, 62, 74, 255))

    q = size * 0.30
    lw = max(1, int(size * 0.055))
    d.rounded_rectangle([size / 2 - q / 2, size / 2 - q / 2,
                         size / 2 + q / 2, size / 2 + q / 2],
                        radius=size * 0.05,
                        outline=(205, 210, 220, 255), width=lw)
    return img


def load_source():
    """读取 icon_source.png，居中裁成正方形。没有就返回 None。"""
    if not os.path.isfile(SOURCE):
        return None
    im = Image.open(SOURCE).convert("RGBA")
    s = min(im.size)
    left = (im.width - s) // 2
    top = (im.height - s) // 2
    return im.crop((left, top, left + s, top + s))


def main():
    src = load_source()
    if src is not None:
        print("使用 icon_source.png 生成图标")

        def at(n):
            return src.resize((n, n), Image.LANCZOS)
    else:
        print("未找到 icon_source.png，生成中性占位图标")

        def at(n):
            return placeholder(n)

    for n in SIZES:
        p = os.path.join(ASSETS_DIR, "icon_%dx%d.png" % (n, n))
        at(n).save(p, "PNG")

    big = at(256)
    big.save(os.path.join(ASSETS_DIR, "icon.ico"), format="ICO",
             sizes=[(n, n) for n in SIZES])
    big.save(os.path.join(ASSETS_DIR, "icon.png"), "PNG")

    print("已生成: icon.ico / icon.png / icon_<size>.png")
    if src is None:
        print("提示：要换成你自己的图标，把图片命名为 icon_source.png 放进本目录再跑一次")


if __name__ == "__main__":
    main()