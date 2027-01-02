#!/usr/bin/env python3
"""Generate custom Vision OS bootloader splash PNGs for GRUB (800x600) and ISOLINUX (640x480).

No external image assets required — draws a crisp obsidian + crimson geometric Vision emblem
and renders typography using installed DejaVu / JetBrains Mono / Liberation fonts.
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_DIR = Path(__file__).resolve().parent.parent / "boot"

FONT_SEARCH_BOLD = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_SEARCH_REGULAR = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_SEARCH_MONO = [
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]


def load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        p = Path(path)
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def hex_points(cx: float, cy: float, radius: float, rotation_deg: float = -90.0) -> list[tuple[float, float]]:
    return [
        (
            cx + radius * math.cos(math.radians(rotation_deg + i * 60)),
            cy + radius * math.sin(math.radians(rotation_deg + i * 60)),
        )
        for i in range(6)
    ]


def render_splash(width: int, height: int, out_path: Path) -> None:
    scale_aa = 2  # Render at 2x resolution for crisp anti-aliased geometry
    rw, rh = width * scale_aa, height * scale_aa
    s = rw / 800.0  # Scale factor relative to 800x600 reference

    # Base obsidian canvas
    img = Image.new("RGBA", (rw, rh), (9, 9, 13, 255))

    # Subtle radial crimson glow behind emblem
    glow = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    em_cx = int(170 * s)
    em_cy = int(162 * s)
    for r, alpha in [(int(165 * s), 26), (int(120 * s), 38), (int(82 * s), 52)]:
        gd.ellipse((em_cx - r, em_cy - r, em_cx + r, em_cy + r), fill=(225, 29, 72, alpha))
    rx, ry = int(690 * s), int(75 * s)
    rr = int(185 * s)
    gd.ellipse((rx - rr, ry - rr, rx + rr, ry + rr), fill=(159, 18, 57, 24))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(30 * s)))
    img = Image.alpha_composite(img, glow)

    # Subtle precision grid accents in top half (alpha-composited cleanly)
    grid_overlay = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
    ov = ImageDraw.Draw(grid_overlay)
    grid_step = int(40 * s)
    for gx in range(grid_step, rw, grid_step):
        ov.line([(gx, 0), (gx, int(290 * s))], fill=(255, 255, 255, 11), width=scale_aa)
    for gy in range(grid_step, int(290 * s), grid_step):
        ov.line([(0, gy), (rw, gy)], fill=(255, 255, 255, 11), width=scale_aa)
    img = Image.alpha_composite(img, grid_overlay)
    draw = ImageDraw.Draw(img)

    # Top crimson accent bar
    draw.rectangle((0, 0, rw, int(4 * s)), fill=(225, 29, 72, 255))

    # Geometric Vision OS emblem (hex shield + stylized eye + crimson core)
    outer_r = 76 * s
    mid_r = 62 * s
    draw.polygon(hex_points(em_cx, em_cy, outer_r), fill=(18, 12, 18, 255), outline=(225, 29, 72, 255), width=int(3.5 * s))
    draw.polygon(hex_points(em_cx, em_cy, mid_r), fill=(24, 14, 22, 255), outline=(145, 42, 68, 255), width=int(1.6 * s))

    # Corner HUD tick arcs around emblem
    tick_r = 88 * s
    for start_a in (20, 110, 200, 290):
        bbox = (em_cx - tick_r, em_cy - tick_r, em_cx + tick_r, em_cy + tick_r)
        draw.arc(bbox, start=start_a, end=start_a + 32, fill=(244, 63, 94, 220), width=int(2.2 * s))

    # Stylized Vision eye silhouette
    eye_w = 46 * s
    eye_h = 26 * s
    eye_top = []
    eye_bot = []
    steps = 48
    for i in range(steps + 1):
        t = (i / steps) * 2.0 - 1.0
        x = em_cx + t * eye_w
        y_off = (1.0 - t * t) * eye_h
        eye_top.append((x, em_cy - y_off))
        eye_bot.append((x, em_cy + y_off))
    draw.polygon(eye_top + eye_bot[::-1], fill=(12, 12, 18, 255), outline=(244, 244, 245, 255), width=int(2.6 * s))

    # Crimson iris & glowing pupil core
    iris_r = 16 * s
    draw.ellipse((em_cx - iris_r, em_cy - iris_r, em_cx + iris_r, em_cy + iris_r), fill=(225, 29, 72, 255), outline=(251, 113, 133, 255), width=int(1.5 * s))
    core_r = 7.5 * s
    draw.ellipse((em_cx - core_r, em_cy - core_r, em_cx + core_r, em_cy + core_r), fill=(255, 241, 242, 255))
    glint_r = 2.6 * s
    draw.ellipse((em_cx - 6 * s - glint_r, em_cy - 6 * s - glint_r, em_cx - 6 * s + glint_r, em_cy - 6 * s + glint_r), fill=(255, 255, 255, 255))

    # Right-side branding typography
    tx = int(288 * s)
    f_eyebrow = load_font(FONT_SEARCH_MONO, int(13 * s))
    f_title = load_font(FONT_SEARCH_BOLD, int(52 * s))
    f_tagline = load_font(FONT_SEARCH_REGULAR, int(20 * s))
    f_badge = load_font(FONT_SEARCH_BOLD, int(15 * s))
    f_meta = load_font(FONT_SEARCH_MONO, int(12 * s))

    draw.text((tx, int(84 * s)), "AI-NATIVE OPERATING SYSTEM", font=f_eyebrow, fill=(251, 113, 133, 255))
    draw.text((tx - int(2 * s), int(105 * s)), "VISION OS", font=f_title, fill=(255, 255, 255, 255))
    draw.text((tx, int(169 * s)), "Intelligence. Built In.", font=f_tagline, fill=(212, 212, 216, 255))

    # "Built by Ansar Shaikh" pill badge
    badge_text = "Built by Ansar Shaikh"
    bx1 = tx
    by1 = int(205 * s)
    bbox_t = draw.textbbox((0, 0), badge_text, font=f_badge)
    tw = bbox_t[2] - bbox_t[0]
    th = bbox_t[3] - bbox_t[1]
    pad_x = int(14 * s)
    pad_y = int(7 * s)
    dot_space = int(16 * s)
    bx2 = bx1 + pad_x * 2 + dot_space + tw
    by2 = by1 + pad_y * 2 + th
    draw.rounded_rectangle(
        (bx1, by1, bx2, by2),
        radius=int(6 * s),
        fill=(32, 16, 24, 255),
        outline=(225, 29, 72, 255),
        width=int(1.6 * s),
    )
    dot_cx = bx1 + pad_x + int(4 * s)
    dot_cy = (by1 + by2) // 2
    dot_r = int(4 * s)
    draw.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=(244, 63, 94, 255))
    draw.text((bx1 + pad_x + dot_space, by1 + pad_y - bbox_t[1]), badge_text, font=f_badge, fill=(255, 241, 242, 255))

    # Muted technical line (Vision OS branding)
    draw.text((tx, int(252 * s)), "v0.1  |  Linux 6.12 LTS  |  x86_64  |  Offline AI", font=f_meta, fill=(161, 161, 170, 255))

    # Clean horizontal divider separating header from boot menu area
    div_y = int(292 * s)
    draw.line([(int(48 * s), div_y), (rw - int(48 * s), div_y)], fill=(63, 63, 70, 255), width=scale_aa)
    draw.line([(int(48 * s), div_y), (int(215 * s), div_y)], fill=(225, 29, 72, 255), width=int(2.4 * s))

    # Subtle bottom container panel for boot menu clarity
    panel_x1 = int(48 * s)
    panel_y1 = int(306 * s)
    panel_x2 = rw - int(48 * s)
    panel_y2 = rh - int(96 * s)
    draw.rounded_rectangle(
        (panel_x1, panel_y1, panel_x2, panel_y2),
        radius=int(8 * s),
        fill=(14, 14, 20, 255),
        outline=(42, 42, 50, 255),
        width=scale_aa,
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    final = img.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
    final.save(out_path, format="PNG", optimize=True)
    print(f"Generated {out_path} ({width}x{height})")


def main() -> None:
    render_splash(800, 600, OUT_DIR / "splash-grub.png")
    render_splash(640, 480, OUT_DIR / "splash-isolinux.png")


if __name__ == "__main__":
    main()
