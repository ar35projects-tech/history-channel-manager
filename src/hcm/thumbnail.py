"""YouTube thumbnail (1280x720): best image, dark gradient, large title text."""
from __future__ import annotations

import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import ROOT

SIZE = (1280, 720)
FONT_CANDIDATES = [
    ROOT / "assets" / "fonts" / "thumbnail.ttf",  # drop any OFL font here (e.g. Anton, Oswald, Bebas Neue)
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/Library/Fonts/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/impact.ttf"),
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_h: int) -> tuple[str, ImageFont.FreeTypeFont]:
    """Largest font size where the wrapped text fits the box."""
    for size in range(120, 40, -4):
        font = _font(size)
        for width in (12, 14, 16, 18, 22):
            lines = textwrap.fill(text, width=width)
            l, t, r, b = draw.multiline_textbbox((0, 0), lines, font=font, spacing=size // 6)
            if r - l <= max_w and b - t <= max_h:
                return lines, font
    font = _font(44)
    return textwrap.fill(text, width=24), font


def make_thumbnail(image: Path | None, text: str, out: Path, accent=(255, 196, 0)) -> Path:
    if image and image.exists():
        bg = ImageOps.fit(Image.open(image).convert("RGB"), SIZE, Image.LANCZOS)
    else:
        bg = Image.new("RGB", SIZE, (24, 20, 16))
    # left-to-right dark gradient keeps text readable over busy paintings
    shade = Image.linear_gradient("L").rotate(90).resize(SIZE)
    shade = shade.point(lambda v: int(v * 0.85))
    bg = Image.composite(Image.new("RGB", SIZE, (0, 0, 0)), bg, shade)
    bg = bg.filter(ImageFilter.UnsharpMask(radius=2, percent=60))

    draw = ImageDraw.Draw(bg)
    box_w, box_h = int(SIZE[0] * 0.58), int(SIZE[1] * 0.72)
    lines, font = _fit_text(draw, text.upper(), box_w, box_h)
    x, y = 60, (SIZE[1] - box_h) // 2
    draw.rectangle([x - 24, y, x - 14, y + box_h], fill=accent)
    draw.multiline_text((x, y), lines, font=font, fill=(255, 255, 255), spacing=font.size // 6,
                        stroke_width=max(2, font.size // 18), stroke_fill=(0, 0, 0))
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.save(out, "JPEG", quality=90)
    return out
