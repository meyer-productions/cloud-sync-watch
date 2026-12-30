#!/usr/bin/env python3
"""Zeichnet Icons und README-Banner (braucht Pillow und Arial)."""
import pathlib

from PIL import Image, ImageDraw, ImageFont

BASE = pathlib.Path(__file__).resolve().parent.parent
ORANGE, SLATE, GREY = "#f56230", "#222a31", "#8b9793"


def icon(size):
    s = 1024
    im = Image.new("RGBA", (s, s))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, s - 1, s - 1), 230, fill=SLATE)
    # Wolke
    for box in ((150, 400, 470, 720), (300, 230, 700, 630), (580, 390, 880, 720)):
        d.ellipse(box, fill=GREY)
    d.rounded_rectangle((150, 520, 880, 720), 100, fill=GREY)
    # Puls: der regelmässige Zeitstempel
    pts = [(90, 570), (350, 570), (430, 400), (560, 760), (650, 570), (934, 570)]
    for width, color in ((150, SLATE), (70, ORANGE)):
        d.line(pts, fill=color, width=width, joint="curve")
        for x, y in (pts[0], pts[-1]):
            if color == ORANGE:
                d.ellipse((x - 35, y - 35, x + 35, y + 35), fill=color)
    mask = Image.new("L", (s, s))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), 230, fill=255)
    im.putalpha(mask)
    return im.resize((size, size), Image.LANCZOS)


def banner(name, bg, fg, muted):
    im = Image.new("RGB", (1280, 320), bg)
    ic = icon(156)
    im.paste(ic, (82, 82), ic)
    d = ImageDraw.Draw(im)
    d.text((286, 86), "Cloud Sync Watch", fill=fg, font=ImageFont.truetype("arialbd.ttf", 64))
    d.text((288, 172), "Know when your Synology stops syncing to Microsoft 365.",
           fill=muted, font=ImageFont.truetype("arial.ttf", 23))
    im.save(BASE / "docs/brand" / name)


if __name__ == "__main__":
    for n in (16, 24, 32, 48, 64, 72, 256):
        icon(n).save(BASE / "src/package/ui/images" / ("icon_%d.png" % n))
    banner("banner-dark-1280x320.png", "#0e1114", "#e8ecea", GREY)
    banner("banner-light-1280x320.png", "#f7f5f3", "#1c1b1a", "#6b6560")
