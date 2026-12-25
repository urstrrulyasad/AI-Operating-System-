#!/usr/bin/env python3
"""Generate custom macOS-inspired Vision OS desktop wallpaper, Calamares installer
branding graphics, and Vision OS emblem PNG/icon.

All artwork is procedurally generated (no external copyrighted images).
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_WALLPAPER = REPO_ROOT / "includes.chroot" / "usr" / "share" / "vision-desktop"
OUT_CALAMARES = REPO_ROOT / "includes.chroot" / "etc" / "calamares" / "branding" / "vision"

FONT_BOLD = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_REG = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_MONO = [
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


def hex_points(cx: float, cy: float, r: float, rot: float = -90.0) -> list[tuple[float, float]]:
    return [
        (cx + r * math.cos(math.radians(rot + i * 60)), cy + r * math.sin(math.radians(rot + i * 60)))
        for i in range(6)
    ]


def draw_emblem(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float) -> None:
    s = radius / 76.0
    draw.polygon(
        hex_points(cx, cy, 76 * s),
        fill=(18, 12, 20, 255),
        outline=(225, 29, 72, 255),
        width=max(2, int(3.8 * s)),
    )
    draw.polygon(
        hex_points(cx, cy, 62 * s),
        fill=(24, 14, 24, 255),
        outline=(159, 42, 74, 255),
        width=max(1, int(1.6 * s)),
    )
    tick_r = 88 * s
    for start_a in (20, 110, 200, 290):
        bbox = (cx - tick_r, cy - tick_r, cx + tick_r, cy + tick_r)
        draw.arc(bbox, start=start_a, end=start_a + 32, fill=(244, 63, 94, 220), width=max(1, int(2.2 * s)))
    eye_w = 46 * s
    eye_h = 26 * s
    top, bot = [], []
    for i in range(49):
        t = (i / 48.0) * 2.0 - 1.0
        x = cx + t * eye_w
        y_off = (1.0 - t * t) * eye_h
        top.append((x, cy - y_off))
        bot.append((x, cy + y_off))
    draw.polygon(top + bot[::-1], fill=(10, 10, 16, 255), outline=(244, 244, 245, 255), width=max(2, int(2.6 * s)))
    iris_r = 16 * s
    draw.ellipse((cx - iris_r, cy - iris_r, cx + iris_r, cy + iris_r), fill=(225, 29, 72, 255), outline=(251, 113, 133, 255), width=max(1, int(1.5 * s)))
    core_r = 7.5 * s
    draw.ellipse((cx - core_r, cy - core_r, cx + core_r, cy + core_r), fill=(255, 241, 242, 255))
    glint_r = 2.6 * s
    draw.ellipse((cx - 6 * s - glint_r, cy - 6 * s - glint_r, cx - 6 * s + glint_r, cy - 6 * s + glint_r), fill=(255, 255, 255, 255))


def generate_wallpaper(out_path: Path, width: int = 1920, height: int = 1080) -> None:
    """macOS-inspired dark abstract luminous wave wallpaper in obsidian, indigo & Vision crimson."""
    img = Image.new("RGBA", (width, height), (8, 9, 16, 255))

    # Rich soft mesh gradients (blurred radial color clouds)
    clouds = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    cd = ImageDraw.Draw(clouds)
    blobs = [
        (width * 0.20, height * 0.26, 620, (124, 22, 64, 145)),    # Deep crimson top-left
        (width * 0.78, height * 0.22, 680, (37, 56, 132, 135)),    # Midnight indigo top-right
        (width * 0.52, height * 0.56, 560, (190, 24, 72, 108)),    # Vision crimson heart
        (width * 0.16, height * 0.82, 540, (67, 29, 112, 128)),    # Velvet violet bottom-left
        (width * 0.84, height * 0.80, 620, (24, 78, 128, 120)),    # Cool sapphire bottom-right
        (width * 0.50, height * 0.44, 340, (244, 63, 94, 72)),     # Warm core bloom
    ]
    for bx, by, br, col in blobs:
        cd.ellipse((bx - br, by - br, bx + br, by + br), fill=col)
    clouds = clouds.filter(ImageFilter.GaussianBlur(radius=190))
    img = Image.alpha_composite(img, clouds)

    # Flowing silky translucent ribbon curves (macOS Sequoia/Sonoma aesthetic)
    ribbons = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ribbons)
    ribbon_defs = [
        (0.62, 175, 1.35, 0.2, 220, (225, 29, 72, 34)),
        (0.68, 140, 1.65, 1.4, 190, (99, 102, 241, 32)),
        (0.36, 155, 1.25, 2.3, 180, (244, 63, 94, 24)),
        (0.50, 120, 1.90, 0.9, 140, (255, 255, 255, 14)),
    ]
    for y_frac, amp, freq, phase, thickness, col in ribbon_defs:
        pts_top = []
        pts_bot = []
        for x in range(0, width + 16, 16):
            t = (x / width) * math.pi * 2.0 * freq + phase
            yc = height * y_frac + math.sin(t) * amp + math.cos(t * 0.5) * (amp * 0.35)
            pts_top.append((x, yc - thickness * 0.5))
            pts_bot.append((x, yc + thickness * 0.5))
        rd.polygon(pts_top + pts_bot[::-1], fill=col)
    ribbons = ribbons.filter(ImageFilter.GaussianBlur(radius=42))
    img = Image.alpha_composite(img, ribbons)

    # Crisp subtle centered watermark emblem & brand signature (ultra-clean, never noisy)
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    em_cx, em_cy = width // 2, int(height * 0.43)
    draw_emblem(od, em_cx, em_cy, 88)
    f_title = load_font(FONT_BOLD, 44)
    f_sub = load_font(FONT_MONO, 16)
    title = "VISION OS"
    tb = od.textbbox((0, 0), title, font=f_title)
    od.text((em_cx - (tb[2] - tb[0]) // 2, em_cy + 122), title, font=f_title, fill=(255, 255, 255, 215))
    sub = "Intelligence. Built In.   •   Built by Ansar Shaikh"
    sb = od.textbbox((0, 0), sub, font=f_sub)
    od.text((em_cx - (sb[2] - sb[0]) // 2, em_cy + 180), sub, font=f_sub, fill=(212, 212, 224, 155))
    img = Image.alpha_composite(img, ov)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG", optimize=True)
    print(f"Generated wallpaper: {out_path}")


def generate_logo(out_path: Path, size: int = 256) -> None:
    aa = 2
    img = Image.new("RGBA", (size * aa, size * aa), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    draw_emblem(d, (size * aa) / 2, (size * aa) / 2, (size * aa) * 0.36)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.resize((size, size), Image.Resampling.LANCZOS).save(out_path, format="PNG", optimize=True)
    print(f"Generated logo: {out_path}")


def generate_calamares_welcome(out_path: Path, width: int = 720, height: int = 360) -> None:
    img = Image.new("RGBA", (width, height), (10, 10, 16, 255))
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((width * 0.1 - 180, height * 0.5 - 180, width * 0.1 + 180, height * 0.5 + 180), fill=(225, 29, 72, 110))
    gd.ellipse((width * 0.85 - 200, height * 0.3 - 200, width * 0.85 + 200, height * 0.3 + 200), fill=(59, 66, 156, 85))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=90))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, width, 4), fill=(225, 29, 72, 255))
    draw_emblem(d, 155, height // 2, 74)
    f_eyebrow = load_font(FONT_MONO, 13)
    f_title = load_font(FONT_BOLD, 48)
    f_sub = load_font(FONT_REG, 20)
    f_badge = load_font(FONT_BOLD, 14)
    f_meta = load_font(FONT_MONO, 12)
    tx = 278
    d.text((tx, 84), "WELCOME TO", font=f_eyebrow, fill=(251, 113, 133, 255))
    d.text((tx - 2, 106), "VISION OS", font=f_title, fill=(255, 255, 255, 255))
    d.text((tx, 168), "Intelligence. Built In.", font=f_sub, fill=(218, 218, 224, 255))
    badge = "Built by Ansar Shaikh"
    bb = d.textbbox((0, 0), badge, font=f_badge)
    d.rounded_rectangle((tx, 206, tx + 42 + (bb[2] - bb[0]), 238), radius=6, fill=(36, 16, 26, 255), outline=(225, 29, 72, 255), width=2)
    d.ellipse((tx + 14, 218, tx + 22, 226), fill=(244, 63, 94, 255))
    d.text((tx + 28, 213), badge, font=f_badge, fill=(255, 241, 242, 255))
    d.text((tx, 256), "Smooth Wayland UI • Local AI • Linux Apps", font=f_meta, fill=(161, 161, 170, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG", optimize=True)
    print(f"Generated Calamares welcome: {out_path}")


def main() -> None:
    generate_wallpaper(OUT_WALLPAPER / "wallpaper.png")
    generate_logo(OUT_WALLPAPER / "vision-logo.png", 256)
    generate_logo(OUT_CALAMARES / "vision-logo.png", 128)
    generate_calamares_welcome(OUT_CALAMARES / "welcome.png")


if __name__ == "__main__":
    main()
