"""The ScreenSight logo, drawn with Pillow so no image assets need shipping."""

from __future__ import annotations

import io
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ACCENT = (139, 92, 246)  # neon violet (pupil)
CYAN = (34, 225, 255)
MAGENTA = (255, 61, 245)
ON = (57, 255, 136)  # neon lime
OFF = (120, 126, 160)  # muted slate


def _gradient(s: int) -> Image.Image:
    """Diagonal cyan → violet → magenta, matching the app's neon theme."""
    small = Image.new("RGB", (64, 64))
    px = small.load()
    stops = [(0.0, CYAN), (0.55, ACCENT), (1.0, MAGENTA)]
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            for (t0, c0), (t1, c1) in pairwise(stops):
                if t <= t1:
                    f = (t - t0) / (t1 - t0)
                    px[x, y] = tuple(int(a + (b - a) * f) for a, b in zip(c0, c1))
                    break
    return small.resize((s, s), Image.Resampling.BICUBIC)


def logo(size: int = 64, status: bool | None = None) -> Image.Image:
    """Eye-in-a-rounded-square. ``status`` adds a green (on) / grey (off) dot."""
    scale = 4  # draw large, downsample for smooth edges
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    tile = Image.new("L", (s, s), 0)
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.24), fill=255)
    img.paste(_gradient(s), (0, 0), tile)
    d = ImageDraw.Draw(img)

    # Eye: the lens-shaped intersection of two circles that both pass through
    # the eye's corners (cx ± w/2, cy) and reach cy ∓ h/2 at the middle.
    cx, cy = s / 2, s / 2
    w, h = s * 0.72, s * 0.44
    radius = ((w / 2) ** 2 + (h / 2) ** 2) / h
    k = radius - h / 2  # distance of each circle's centre from cy
    upper = Image.new("L", (s, s), 0)
    ImageDraw.Draw(upper).ellipse(
        (cx - radius, cy + k - radius, cx + radius, cy + k + radius), fill=255
    )
    lower = Image.new("L", (s, s), 0)
    ImageDraw.Draw(lower).ellipse(
        (cx - radius, cy - k - radius, cx + radius, cy - k + radius), fill=255
    )
    img.paste((255, 255, 255, 255), (0, 0), ImageChops.multiply(upper, lower))

    pr = s * 0.13
    d.ellipse((cx - pr, cy - pr, cx + pr, cy + pr), fill=(12, 10, 32, 255))
    pr2 = s * 0.05
    d.ellipse((cx - pr2, cy - pr2, cx + pr2, cy + pr2), fill=CYAN + (255,))

    if status is not None:
        dr = s * 0.17
        x0, y0 = s - dr * 2 - s * 0.02, s - dr * 2 - s * 0.02
        d.ellipse(
            (x0 - s * 0.03, y0 - s * 0.03, x0 + dr * 2 + s * 0.03, y0 + dr * 2 + s * 0.03),
            fill=(5, 6, 15, 255),
        )
        d.ellipse((x0, y0, x0 + dr * 2, y0 + dr * 2), fill=(ON if status else OFF) + (255,))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def logo_png_bytes(size: int = 128) -> bytes:
    buf = io.BytesIO()
    logo(size).save(buf, "PNG")
    return buf.getvalue()


def write_ico(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    logo(256).save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)])
    return path
