#!/usr/bin/env python3
"""Build all Vision OS branding assets from the user's Avengers-style metallic V master artwork.

Outputs:
- iso/includes.chroot/usr/share/vision-desktop/vision-logo.png (256x256 RGBA, feathered transparent emblem)
- iso/includes.chroot/etc/calamares/branding/vision/vision-logo.png (128x128 RGBA)
- iso/includes.chroot/usr/share/vision-desktop/wallpaper.png (1920x1080 widescreen cosmic hero)
- iso/includes.chroot/etc/calamares/branding/vision/welcome.png (720x360 Calamares banner)
- iso/boot/splash-grub.png (800x600 UEFI GRUB boot screen)
- iso/boot/splash-isolinux.png (640x480 BIOS ISOLINUX boot screen)
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ISO_ROOT = Path(__file__).resolve().parent.parent
MASTER = ISO_ROOT / "assets" / "vision-avengers-master.jpg"
OUT_DESKTOP = ISO_ROOT / "includes.chroot" / "usr" / "share" / "vision-desktop"
OUT_CAL = ISO_ROOT / "includes.chroot" / "etc" / "calamares" / "branding" / "vision"
OUT_BOOT = ISO_ROOT / "boot"

FONT_BOLD = [
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_MONO = [
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]
FONT_REG = [
    "/cache/vision-rootfs/chroot/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(paths: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in paths:
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def extract_transparent_emblem(master: Image.Image) -> Image.Image:
    """Crop the metallic V circular emblem and knock out pure dark background cleanly."""
    # Master is 1024x682; emblem centered around (512, 232)
    crop = master.crop((282, 16, 742, 448)).convert("RGBA")
    w, h = crop.size
    px = crop.load()
    cx, cy = w / 2.0, h / 2.0
    max_r = min(w, h) * 0.49
    for y in range(h):
        for x in range(w):
            r, g, b, _ = px[x, y]
            lum = max(r, g, b)
            dist = math.hypot(x - cx, y - cy)
            # Outer radial feather so corners never appear
            edge = 1.0 - max(0.0, min(1.0, (dist - max_r * 0.86) / (max_r * 0.14)))
            # Smooth luminance alpha inside outer ring while keeping metallic steel opaque
            if dist < max_r * 0.72:
                # Keep interior dark rings opaque enough, fade only near-black outer void
                alpha = 255 if lum > 18 else int((lum / 18.0) * 200)
            else:
                alpha = 255 if lum > 42 else int(max(0, (lum - 10) / 32.0) * 255)
            px[x, y] = (r, g, b, int(alpha * edge))
    # Resize to square centered RGBA
    side = max(w, h)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(crop, ((side - w) // 2, (side - h) // 2), crop)
    return sq


def build_wallpaper(master: Image.Image, out_path: Path) -> None:
    W, H = 1920, 1080
    # Start with deep cosmic black matching master edges
    canvas = Image.new("RGBA", (W, H), (3, 4, 7, 255))

    # Stretch subtle blurred horizon strip across full width so red planetary arc runs edge-to-edge
    horizon = master.crop((0, 560, master.width, master.height)).resize((W, int(H * 0.24)), Image.Resampling.LANCZOS).convert("RGBA")
    horizon_mask = Image.new("L", horizon.size, 0)
    md = ImageDraw.Draw(horizon_mask)
    for y in range(horizon.height):
        a = int(min(1.0, y / (horizon.height * 0.45)) * 220)
        md.line([(0, y), (horizon.width, y)], fill=a)
    canvas.paste(horizon, (0, H - horizon.height), horizon_mask)

    # Subtle radial crimson ambient behind hero
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((W // 2 - 520, H // 2 - 420, W // 2 + 520, H // 2 + 260), fill=(220, 20, 52, 46))
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(radius=110)))

    # Place crisp aspect-preserved master hero artwork shifted slightly upward so badge sits cleanly underneath
    hero_h = int(H * 0.92)
    hero_w = int(master.width * (hero_h / master.height))
    hero = master.resize((hero_w, hero_h), Image.Resampling.LANCZOS).convert("RGBA")
    hero = ImageEnhance.Contrast(hero).enhance(1.06)
    hmask = Image.new("L", (hero_w, hero_h), 255)
    hmd = ImageDraw.Draw(hmask)
    fade_x = 140
    for i in range(fade_x):
        a = int((i / fade_x) * 255)
        hmd.line([(i, 0), (i, hero_h)], fill=a)
        hmd.line([(hero_w - 1 - i, 0), (hero_w - 1 - i, hero_h)], fill=a)
    fade_y = 45
    for i in range(fade_y):
        a = int((i / fade_y) * 255)
        hmd.line([(0, i), (hero_w, i)], fill=min(a, 255))
    canvas.paste(hero, ((W - hero_w) // 2, 0), hmask)

    # Subtle brushed-steel attribution signature cleanly in the bottom-right (never overlaps hero text!)
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    txt = "BUILT BY ANSAR SHAIKH"
    fm = load_font(FONT_MONO, 13)
    tb = d.textbbox((0, 0), txt, font=fm)
    tw = tb[2] - tb[0]
    tx = W - tw - 42
    ty = H - 46
    d.rounded_rectangle((tx - 16, ty - 7, tx + tw + 16, ty + 22), radius=12, fill=(10, 11, 16, 195), outline=(226, 232, 240, 92), width=1)
    d.text((tx, ty), txt, font=fm, fill=(226, 232, 240, 230))
    canvas = Image.alpha_composite(canvas, ov)

    OUT_DESKTOP.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
    print(f"Saved wallpaper -> {out_path}")


def build_calamares_welcome(master: Image.Image, out_path: Path) -> None:
    W, H = 720, 360
    canvas = Image.new("RGBA", (W, H), (4, 5, 8, 255))
    hero_h = H
    hero_w = int(master.width * (hero_h / master.height))
    hero = master.resize((hero_w, hero_h), Image.Resampling.LANCZOS).convert("RGBA")
    canvas.paste(hero, ((W - hero_w) // 2, 0), hero)

    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rectangle((0, 0, W, 3), fill=(255, 31, 61, 255))
    txt = "Built by Ansar Shaikh"
    fb = load_font(FONT_BOLD, 12)
    bb = d.textbbox((0, 0), txt, font=fb)
    tw = bb[2] - bb[0]
    d.rounded_rectangle((W - tw - 48, 14, W - 14, 38), radius=12, fill=(12, 13, 18, 215), outline=(255, 31, 61, 220), width=1)
    d.ellipse((W - tw - 38, 22, W - tw - 30, 30), fill=(255, 59, 86, 255))
    d.text((W - tw - 25, 18), txt, font=fb, fill=(255, 241, 242, 255))

    OUT_CAL.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(canvas, ov).convert("RGB").save(out_path, format="PNG", optimize=True)
    print(f"Saved Calamares welcome -> {out_path}")


def build_boot_splash(emblem: Image.Image, width: int, height: int, out_path: Path) -> None:
    aa = 2
    rw, rh = width * aa, height * aa
    s = rw / 800.0

    img = Image.new("RGBA", (rw, rh), (4, 5, 9, 255))
    # Subtle Avengers crimson reactor glow + planetary bottom edge glow
    glow = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((int(10 * s), int(10 * s), int(330 * s), int(310 * s)), fill=(255, 31, 61, 56))
    gd.ellipse((int(160 * s), rh - int(26 * s), rw - int(160 * s), rh + int(60 * s)), fill=(255, 31, 61, 48))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(radius=int(34 * s))))

    # Subtle metallic top accent bar
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, rw, int(4 * s)), fill=(255, 31, 61, 255))

    # User's actual metallic Avengers-style V emblem on the left
    em_sz = int(208 * s)
    em_rs = emblem.resize((em_sz, em_sz), Image.Resampling.LANCZOS)
    img.paste(em_rs, (int(56 * s), int(56 * s)), em_rs)

    d = ImageDraw.Draw(img)
    tx = int(292 * s)
    f_ey = load_font(FONT_MONO, int(13 * s))
    f_ti = load_font(FONT_BOLD, int(52 * s))
    f_tag = load_font(FONT_REG, int(19 * s))
    f_bdg = load_font(FONT_BOLD, int(15 * s))
    f_mt = load_font(FONT_MONO, int(12 * s))

    d.text((tx, int(82 * s)), "AI-NATIVE OPERATING SYSTEM", font=f_ey, fill=(255, 86, 108, 255))
    # Brushed-titanium white VISION + reactor crimson OS
    d.text((tx - int(2 * s), int(104 * s)), "VISION ", font=f_ti, fill=(238, 241, 246, 255))
    vw = d.textbbox((0, 0), "VISION ", font=f_ti)[2]
    d.text((tx - int(2 * s) + vw, int(104 * s)), "OS", font=f_ti, fill=(255, 31, 61, 255))
    d.text((tx, int(168 * s)), "Intelligence. Built In.", font=f_tag, fill=(203, 213, 225, 255))

    # Built by Ansar Shaikh brushed-steel & crimson badge
    badge = "Built by Ansar Shaikh"
    bb = d.textbbox((0, 0), badge, font=f_bdg)
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    bx1, by1 = tx, int(204 * s)
    bx2, by2 = bx1 + int(42 * s) + bw, by1 + int(14 * s) + bh
    d.rounded_rectangle((bx1, by1, bx2, by2), radius=int(6 * s), fill=(24, 14, 20, 255), outline=(255, 31, 61, 235), width=int(1.8 * s))
    d.ellipse((bx1 + int(13 * s), (by1 + by2) // 2 - int(4 * s), bx1 + int(21 * s), (by1 + by2) // 2 + int(4 * s)), fill=(255, 59, 86, 255))
    d.text((bx1 + int(29 * s), by1 + int(7 * s) - bb[1]), badge, font=f_bdg, fill=(255, 241, 242, 255))

    d.text((tx, int(252 * s)), "v0.1  |  Linux 6.12 LTS  |  x86_64  |  Offline AI", font=f_mt, fill=(148, 163, 184, 255))

    # Metallic divider
    div_y = int(292 * s)
    d.line([(int(48 * s), div_y), (rw - int(48 * s), div_y)], fill=(148, 163, 184, 95), width=scale_w(aa))
    d.line([(int(48 * s), div_y), (int(235 * s), div_y)], fill=(255, 31, 61, 255), width=int(2.6 * s))

    # Dark steel menu container panel
    d.rounded_rectangle(
        (int(48 * s), int(306 * s), rw - int(48 * s), rh - int(96 * s)),
        radius=int(8 * s),
        fill=(11, 12, 18, 235),
        outline=(148, 163, 184, 70),
        width=aa,
    )

    OUT_BOOT.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").resize((width, height), Image.Resampling.LANCZOS).save(out_path, format="PNG", optimize=True)
    print(f"Saved boot splash -> {out_path} ({width}x{height})")


def scale_w(aa: int) -> int:
    return max(1, aa)


def main() -> None:
    master = Image.open(MASTER).convert("RGB")
    emblem = extract_transparent_emblem(master)
    OUT_DESKTOP.mkdir(parents=True, exist_ok=True)
    OUT_CAL.mkdir(parents=True, exist_ok=True)
    emblem.resize((256, 256), Image.Resampling.LANCZOS).save(OUT_DESKTOP / "vision-logo.png", format="PNG", optimize=True)
    emblem.resize((128, 128), Image.Resampling.LANCZOS).save(OUT_CAL / "vision-logo.png", format="PNG", optimize=True)
    print("Saved transparent metallic emblems -> vision-logo.png (256 & 128)")
    build_wallpaper(master, OUT_DESKTOP / "wallpaper.png")
    build_calamares_welcome(master, OUT_CAL / "welcome.png")
    build_boot_splash(emblem, 800, 600, OUT_BOOT / "splash-grub.png")
    build_boot_splash(emblem, 640, 480, OUT_BOOT / "splash-isolinux.png")


if __name__ == "__main__":
    main()
