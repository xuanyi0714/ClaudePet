"""QA sheet: composite processed frames over white / dark / checker backgrounds.

usage: preview_frames.py <out.png> <clip_id>:<frame> [<clip_id>:<frame> ...] [--zoom x0,y0,x1,y1]
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FRAMES = ROOT / "assets" / "frames"


def backgrounds(w, h):
    white = np.full((h, w, 3), 250, np.uint8)
    dark = np.full((h, w, 3), (32, 33, 38), np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    chk = (((yy // 16) + (xx // 16)) % 2).astype(np.uint8)
    checker = np.where(chk[..., None] == 1, 200, 140).astype(np.uint8).repeat(3, axis=2)
    return [white, dark, checker]


def comp(rgba, bg):
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    return (rgba[..., :3].astype(np.float32) * a + bg.astype(np.float32) * (1 - a)).astype(np.uint8)


def main():
    out = Path(sys.argv[1])
    args = sys.argv[2:]
    zoom = None
    if "--zoom" in args:
        i = args.index("--zoom")
        zoom = [int(v) for v in args[i + 1].split(",")]
        args = args[:i] + args[i + 2:]
    cols = []
    for spec in args:
        cid, fr = spec.split(":")
        rgba = np.array(Image.open(FRAMES / cid / f"{int(fr):04d}.webp").convert("RGBA"))
        if zoom:
            x0, y0, x1, y1 = zoom
            rgba = rgba[y0:y1, x0:x1]
            rgba = np.array(Image.fromarray(rgba).resize(((x1 - x0) * 2, (y1 - y0) * 2), Image.NEAREST))
        h, w = rgba.shape[:2]
        col = np.vstack([comp(rgba, bg) for bg in backgrounds(w, h)])
        cols.append(col)
    sheet = np.hstack(cols)
    if not zoom and sheet.shape[1] > 1800:
        f = 1800 / sheet.shape[1]
        sheet = np.array(Image.fromarray(sheet).resize((1800, int(sheet.shape[0] * f)), Image.LANCZOS))
    Image.fromarray(sheet).save(out)
    print(out, sheet.shape)


if __name__ == "__main__":
    main()
