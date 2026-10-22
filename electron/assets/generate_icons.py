# -*- coding: utf-8 -*-
"""Generate LC logo icon set for LinYuanClaw - drawn programmatically"""
import os
import math
from PIL import Image, ImageDraw, ImageFont

ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))

def draw_lc_icon(size):
    """Draw the LC logo at given size"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Margin
    m = size * 0.08
    # Draw area
    ax, ay = m, m
    aw, ah = size - 2 * m, size - 2 * m

    # Background: dark rounded rect with subtle gradient feel
    bg_color = (18, 18, 28, 255)
    draw.rounded_rectangle([ax, ay, ax + aw, ay + ah],
                           radius=size * 0.15, fill=bg_color)

    # L letter - bold, left side
    lw = aw * 0.32   # L width
    lh = ah * 0.68   # L height
    lt = ay + ah * 0.14  # L top
    ll = ax + aw * 0.12  # L left
    l_thickness = size * 0.10

    # L vertical bar
    draw.rounded_rectangle(
        [ll, lt, ll + l_thickness, lt + lh],
        radius=l_thickness * 0.3,
        fill=(200, 205, 215, 255)
    )
    # L horizontal bar
    draw.rounded_rectangle(
        [ll, lt + lh - l_thickness, ll + lw, lt +lh],
        radius=l_thickness * 0.3,
        fill=(200, 205, 215, 255)
    )

    # C letter - right side, with swoosh/feather
    cx = ax + aw * 0.54  # C center x
    cy = ay + ah * 0.48  # C center y
    c_outer_r = ah * 0.34  # C outer radius
    c_inner_r = ah * 0.20  # C inner radius (thickness)
    c_thickness = c_outer_r - c_inner_r

    # Draw C as an arc (partial circle from ~220deg to ~500deg / -160deg to 140deg)
    def draw_thick_arc(cx, cy, r_outer, r_inner, start_deg, end_deg, color, steps=60):
        """Draw a thick arc by filling between two arcs"""
        outer_pts = []
        inner_pts = []
        for i in range(steps + 1):
            t = start_deg + (end_deg - start_deg) * i / steps
            rad = math.radians(t)
            outer_pts.append((cx + r_outer * math.cos(rad), cy + r_outer * math.sin(rad)))
        for i in range(steps, -1, -1):
            t = start_deg + (end_deg - start_deg) * i / steps
            rad = math.radians(t)
            inner_pts.append((cx + r_inner * math.cos(rad), cy + c_inner_r * math.sin(rad)))

        all_pts = outer_pts + inner_pts
        if len(all_pts) >= 3:
            draw.polygon(all_pts, fill=color)

    # Main C body: arc from about 200deg to 520deg (covering left, top, right, bottom but open on right side)
    draw_thick_arc(cx, cy, c_outer_r, c_inner_r, 210, 510, (200, 205, 215, 255), steps=80)

    # Swoosh/feather - 3 lines extending from top-right of C going up and right
    swoosh_base_x = cx + c_outer_r * math.cos(math.radians(50))
    swoosh_base_y = cy + c_outer_r * math.sin(math.radians(50))

    sw_colors = [
        (180, 185, 200, 245),
        (160, 165, 185, 210),
        (140, 148, 175, 170),
    ]

    for i, color in enumerate(sw_colors):
        offset = i * size * 0.032
        end_x = swoosh_base_x + aw * 0.38 + offset * 2
        end_y = swoosh_base_y - ah * 0.35 - offset * 3
        ctrl_x = swoosh_base_x + aw * 0.15
        ctrl_y = swoosh_base_y - ah * 0.25

        # Draw as a thick curved line using small line segments
        sw_thickness = max(1, size * (0.030 - i * 0.006))
        points = []
        for t in range(20):
            s = t / 19.0
            # Quadratic bezier
            bx = (1-s)**2 * swoosh_base_x + 2*(1-s)*s * ctrl_x + s**2 * end_x
            by = (1-s)**2 * swoosh_base_y + 2*(1-s)*s * ctrl_y + s**2 * end_y
            points.append((bx, by))

        if len(points) >= 2:
            for j in range(len(points) - 1):
                x1, y1 = points[j]
                x2, y2 = points[j+1]
                dx = x2 - x1
                dy = y2 - y1
                length = math.sqrt(dx*dx + dy*dy) or 1
                nx = -dy / length * sw_thickness / 2
                ny = dx / length * sw_thickness / 2
                draw.line([x1+nx, y1+ny, x2+nx, y2+ny], fill=color, width=max(1,int(sw_thickness)))
                draw.line([x1-nx, y1-ny, x2-nx, y2-ny], fill=color, width=max(1,int(sw_thickness)))

    return img


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]

    print("Generating LC icons...")
    for size in sizes:
        img = draw_lc_icon(size)
        png_path = os.path.join(ASSETS_DIR, f"icon_{size}x{size}.png")
        img.save(png_path, "PNG")
        print(f"  {png_path}")

    # ICO file (multi-resolution)
    ico_path = os.path.join(ASSETS_DIR, "icon.ico")
    img_256 = draw_lc_icon(256)
    img_128 = draw_lc_icon(128)
    img_64 = draw_lc_icon(64)
    img_48 = draw_lc_icon(48)
    img_32 = draw_lc_icon(32)
    img_24 = draw_lc_icon(24)
    img_16 = draw_lc_icon(16)
    img_256.save(ico_path, format="ICO",
                 sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(24,24),(16,16)],
                 images=[img_256, img_128, img_64, img_48, img_32, img_24, img_16])
    print(f"\n  {ico_path}")

    # Primary PNG
    png_main = os.path.join(ASSETS_DIR, "icon.png")
    img_256.save(png_main, "PNG")
    print(f"  {png_main}")

    print("\nDone!")


if __name__ == "__main__":
    main()
