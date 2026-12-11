"""Render a story to a 1080x1920 PNG with Pillow.

A pixel-for-pixel port of the canvas renderer in web/index.html, so stories made
from the CLI or the daily job look the same as the ones made in the web studio.
Layouts: "panel" (photo in a rounded frame on teal / white / slate) and "bleed"
(full-screen photo with a dark fade).
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import resolve

W, H = 1080, 1920
FONTS = {400: "assets/fonts/Inter-Regular.ttf", 500: "assets/fonts/Inter-Medium.ttf",
         700: "assets/fonts/Inter-Bold.ttf"}


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


@lru_cache(maxsize=32)
def font(weight: int, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(resolve(FONTS[weight])), size)


def wrap(text: str, f: ImageFont.FreeTypeFont, maxw: int) -> list[str]:
    out: list[str] = []
    for para in str(text or "").split("\n"):
        cur = ""
        for w in para.split():
            t = (cur + " " + w).strip()
            if f.getlength(t) <= maxw:
                cur = t
            else:
                if cur:
                    out.append(cur)
                cur = w
        out.append(cur)
    return out


def cover(im: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(im.convert("RGB"), (w, h), Image.LANCZOS, centering=(0.5, 0.5))


def lines(d: ImageDraw.ImageDraw, ls: list[str], x: int, y: float, lh: int, f, fill) -> float:
    for l in ls:
        d.text((x, y), l, font=f, fill=fill, anchor="la")
        y += lh
    return y


def pill(d: ImageDraw.ImageDraw, x: int, y: float, text: str, bg, fg, size: int) -> float:
    f = font(500, size)
    tw = f.getlength(text)
    d.rounded_rectangle((x, y, x + tw + 48, y + 64), radius=32, fill=bg)
    d.text((x + 24, y + 33), text, font=f, fill=fg, anchor="lm")
    return y + 64


def vgrad(w: int, h: int, rgb, a0: float, a1: float) -> Image.Image:
    col = Image.linear_gradient("L").resize((1, h))
    col = col.point(lambda v: int(255 * (a0 + (a1 - a0) * v / 255)))
    layer = Image.new("RGBA", (w, h), rgb + (0,))
    layer.putalpha(col.resize((w, h)))
    return layer


def recolor_logo(logo: Image.Image, rgb) -> Image.Image:
    """Turn the white logo slate for light backgrounds (keeps coloured accents)."""
    from PIL import ImageChops
    px = logo.convert("RGBA")
    r, g, b, a = px.split()
    white = [ch.point(lambda v: 255 if v > 200 else 0) for ch in (r, g, b)]
    mask = ImageChops.multiply(ImageChops.multiply(white[0], white[1]), white[2])
    mask = ImageChops.multiply(mask, a.point(lambda v: 255 if v else 0))
    solid = Image.new("RGBA", px.size, rgb + (0,))
    solid.putalpha(a)
    return Image.composite(solid, px, mask)


def render(story: dict, photo_path: str | Path, cfg: dict, logo_path: str | Path | None = None) -> Image.Image:
    c = cfg["brand"]["colors"]
    TEAL, SKY, SLATE, WHITE = (hex_rgb(c[k]) for k in ("teal", "sky", "slate", "white"))
    photo = Image.open(photo_path)
    logo = Image.open(logo_path).convert("RGBA") if logo_path and Path(logo_path).exists() else None
    kicker = str(story.get("kicker") or "").upper()

    if story.get("layout") == "bleed":
        img = cover(photo, W, H).convert("RGBA")
        img.alpha_composite(vgrad(W, 300, SLATE, 0.51, 0.0), (0, 0))
        y0 = int(H * 0.38)
        fade = vgrad(W, int(H * 0.40), SLATE, 0.0, 0.84)
        img.alpha_composite(fade, (0, y0))
        img.alpha_composite(Image.new("RGBA", (W, H - y0 - fade.height), SLATE + (int(255 * 0.84),)),
                            (0, y0 + fade.height))
        if logo:
            img.alpha_composite(logo, ((W - logo.width) // 2, 150))
        d = ImageDraw.Draw(img)
        hf, bf = font(700, 84), font(400, 40)
        hl = wrap(story.get("headline", ""), hf, W - 160)
        bl = wrap(story["body"], bf, W - 160) if story.get("body") else []
        y = H - 330 - (64 + 40 + len(hl) * 98 + (30 + len(bl) * 54 if bl else 0))
        y = pill(d, 80, y, kicker, TEAL, WHITE, 30) + 40
        y = lines(d, hl, 80, y, 98, hf, WHITE)
        if bl:
            lines(d, bl, 80, y + 30, 54, bf, (0xEB, 0xF0, 0xF0))
        if story.get("footer"):
            d.text((80, H - 300), story["footer"], font=font(500, 34), fill=SKY, anchor="la")
        return img.convert("RGB")

    bgn = story.get("bg") if story.get("bg") in ("teal", "white", "slate") else "teal"
    bg, fg, sub = {"teal": (TEAL, WHITE, (0xDC, 0xF0, 0xF2)), "white": (WHITE, SLATE, (0x50, 0x5A, 0x5C)),
                   "slate": (SLATE, WHITE, (0xC8, 0xD2, 0xD4))}[bgn]
    img = Image.new("RGBA", (W, H), bg + (255,))
    if logo:
        lg = recolor_logo(logo, SLATE) if bgn == "white" else logo
        img.alpha_composite(lg, ((W - lg.width) // 2, 150))
    frame = cover(photo, 960, 760).convert("RGBA")
    mask = Image.new("L", (960, 760), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 959, 759), radius=36, fill=255)
    img.paste(frame, (60, 300), mask)
    d = ImageDraw.Draw(img)
    kb, kf = (WHITE, TEAL) if bgn == "teal" else (TEAL, WHITE)
    y = pill(d, 60, 1110, kicker, kb, kf, 28) + 36
    hf = font(700, 76)
    y = lines(d, wrap(story.get("headline", ""), hf, W - 120), 60, y, 88, hf, fg)
    if story.get("body"):
        bf = font(400, 38)
        lines(d, wrap(story["body"], bf, W - 120), 60, y + 24, 52, bf, sub)
    if story.get("footer"):
        d.text((60, H - 300), story["footer"], font=font(500, 34), fill=WHITE if bgn == "teal" else sub, anchor="la")
    return img.convert("RGB")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "story").lower()).strip("-")[:40] or "story"
