"""Turn the blue-screen action videos into transparent per-frame WebP sprites.

Run:  .venv\\Scripts\\python.exe tools\\build_assets.py [--only 13_happy_flower ...]

Output: assets/frames/<clip_id>/0000.webp ...  plus assets/frames/manifest.json

Pipeline per frame
 1. normalise to 1080x1920 (two clips are 720p), crop a fixed stage, scale to the sprite canvas
 2. key the blue screen: alpha from "blueness" (B - max(R, G)) relative to the frame's own
    background colour, so compression drift between clips does not matter
 3. un-mix semi-transparent edge pixels against the known background and clamp blue spill
 4. drop tiny faint specks (compression noise / far dust) but keep real effects
 5. fade anything that touches the stage edge, zero RGB where alpha is 0
 6. ease the first/last frames onto the shared idle pose so clips join without a pop
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
VIDEOS = ROOT / "assets" / "videos"
OUT = ROOT / "assets" / "frames"

SRC_W, SRC_H = 1080, 1920
STAGE_Y0, STAGE_Y1 = 150, 1570          # vertical slice of the source that every clip fits in
SCALE = 0.6
CANVAS_W = int(SRC_W * SCALE)            # 648
CANVAS_H = int((STAGE_Y1 - STAGE_Y0) * SCALE)  # 852
FPS = 24
EDGE_FADE = 18                           # px at canvas scale
EASE_IN, EASE_OUT = 3, 6                 # frames blended toward the idle pose

# clip id -> (source file, options)
CLIPS: dict[str, dict] = {
    "idle_hug_book":     {"src": "01_idle_hug_book.mp4", "loop": True},
    "book_roof":         {"src": "02_book_roof.mp4"},
    "flower_pinwheel":   {"src": "03_flower_pinwheel.mp4"},
    "bookmark_fishing":  {"src": "04_bookmark_fishing.mp4"},
    "blow_dust":         {"src": "05_blow_dust.mp4"},
    "book_stack":        {"src": "06_book_stack.mp4"},
    "paper_crane":       {"src": "07_paper_crane.mp4"},
    "tidy_skirt":        {"src": "08_tidy_skirt.mp4"},
    "hide_behind_book":  {"src": "09_hide_behind_book.mp4"},
    "skirt_twirl":       {"src": "10_skirt_twirl.mp4"},
    "sunflower_stamp":   {"src": "11_sunflower_stamp.mp4"},
    "knock_screen":      {"src": "12_knock_screen.mp4"},
    "happy_flower":      {"src": "13_happy_flower.mp4"},
    "receive_letter":    {"src": "14_receive_letter.mp4"},
    "thinking_stars":    {"src": "15_thinking_stars.mp4"},
    "page_stream":       {"src": "16_page_stream.mp4"},
    "cut_and_paste":     {"src": "17_cut_and_paste.mp4"},
    "crank_gears":       {"src": "18_crank_gears.mp4"},
    "paper_helpers":     {"src": "19_paper_helpers.mp4"},
    "question_sign":     {"src": "20_question_sign.mp4"},
    "compress_booklet":  {"src": "21_compress_booklet.mp4"},
    "spilled_ink":       {"src": "22_spilled_ink.mp4"},
    "book_bloom":        {"src": "23_book_bloom.mp4"},
    "pocket_watch":      {"src": "24_pocket_watch.mp4"},
    "watch_panic":       {"src": "25_watch_panic.mp4"},
    # drag chain: lift (idle -> suspended) -> loop (suspended) -> landing (suspended -> idle)
    "drag_lift":         {"src": "26a_drag_lift.mp4", "end": 53, "ease_out": False},
    "drag_loop":         {"src": "26b_drag_loop.mp4", "loop": True, "ease_in": False, "ease_out": False},
    "dizzy":             {"src": "27_dizzy.mp4"},
    "landing_float":     {"src": "28_landing_float.mp4", "ease_in": False},
    "morning_light":     {"src": "29_morning_light.mp4"},
    "lamp_reminder":     {"src": "30_lamp_reminder.mp4"},
    # work actions v2: whole-body, steady busy middle that the pet loops while Claude works
    "work_typewriter":   {"src": "31_w1_typewriter.mp4"},
    "work_think_sway":   {"src": "32_w2_think_sway.mp4", "fit_overhead": 0.68},   # cloud pokes above the stage
    "work_page_flip":    {"src": "33_w3_page_flip.mp4"},
    "work_quill_write":  {"src": "34_w4_quill_write.mp4"},
}


# ---------------------------------------------------------------- keying

def to_canvas(frame_bgr: np.ndarray) -> np.ndarray:
    if frame_bgr.shape[1] != SRC_W or frame_bgr.shape[0] != SRC_H:
        frame_bgr = cv2.resize(frame_bgr, (SRC_W, SRC_H), interpolation=cv2.INTER_CUBIC)
    stage = frame_bgr[STAGE_Y0:STAGE_Y1]
    return cv2.resize(stage, (CANVAS_W, CANVAS_H), interpolation=cv2.INTER_AREA)


def fit_overhead(frame_bgr: np.ndarray, s: float, head_y: int = 400) -> np.ndarray:
    """Shrink floating effects that sit entirely above the head (e.g. a thought cloud reaching
    past the top of the stage) about their bottom-centre.  Same factor every frame: no popping."""
    c = frame_bgr.astype(np.int32)
    fg = ((c[..., 0] - np.maximum(c[..., 1], c[..., 2])) < 60).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(fg[:head_y], 8)
    ids = [k for k in range(1, n) if st[k][4] > 20 and st[k][1] + st[k][3] < head_y - 2]
    if not ids:
        return frame_bgr
    m = np.isin(lab, ids).astype(np.uint8)
    m = cv2.dilate(m, np.ones((9, 9), np.uint8))                 # take the soft edges along
    ys, xs = np.where(m > 0)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    out = frame_bgr.copy()
    patch = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    pm = m[y0:y1, x0:x1].astype(np.float32)
    bg = background_colour(frame_bgr)
    region = out[y0:y1, x0:x1].astype(np.float32)
    region = region * (1 - pm[..., None]) + bg[None, None, :] * pm[..., None]   # erase the original
    out[y0:y1, x0:x1] = np.clip(region, 0, 255).astype(np.uint8)
    w, h = x1 - x0, y1 - y0
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    sp = cv2.resize(patch, (nw, nh), interpolation=cv2.INTER_AREA)
    sm = cv2.resize(pm, (nw, nh), interpolation=cv2.INTER_AREA)[..., None]
    cx = (x0 + x1) // 2
    dx0, dy0 = cx - nw // 2, y1 - nh
    dst = out[dy0:dy0 + nh, dx0:dx0 + nw].astype(np.float32)
    out[dy0:dy0 + nh, dx0:dx0 + nw] = np.clip(sp * sm + dst * (1 - sm), 0, 255).astype(np.uint8)
    return out


def background_colour(img: np.ndarray) -> np.ndarray:
    b = np.concatenate([img[:4].reshape(-1, 3), img[-4:].reshape(-1, 3),
                        img[:, :4].reshape(-1, 3), img[:, -4:].reshape(-1, 3)])
    return np.median(b, axis=0).astype(np.float32)


def key_frame(img_bgr: np.ndarray) -> np.ndarray:
    """Return straight-alpha RGBA uint8."""
    c = img_bgr.astype(np.float32)
    bg = background_colour(img_bgr)
    b, g, r = c[..., 0], c[..., 1], c[..., 2]
    bg_spill = bg[0] - max(bg[1], bg[2])                 # ~140 for #2F6EFA
    spill = b - np.maximum(r, g)
    # 0.7: anything at least 70% as "blue" as the screen counts as screen. This also swallows the
    # light sharpening halo AI video leaves around dark line art.
    alpha = 1.0 - np.clip(spill / max(0.7 * bg_spill, 1.0), 0.0, 1.0)

    # colour distance guards against foreground that happens to be bluish but far from the screen
    dist = np.linalg.norm(c - bg[None, None, :], axis=2)
    alpha = np.maximum(alpha, np.clip((dist - 170.0) / 60.0, 0.0, 1.0))

    alpha = np.where(alpha < 0.10, 0.0, alpha)
    alpha = np.where(alpha > 0.90, 1.0, alpha)

    # un-mix: C = a*F + (1-a)*B  ->  F = (C - (1-a)B) / a
    a3 = np.maximum(alpha, 1e-3)[..., None]
    fg = (c - (1.0 - alpha)[..., None] * bg[None, None, :]) / a3
    fg = np.clip(fg, 0.0, 255.0)

    # every shape in this art style has a dark outline, so a bright, mostly transparent pixel at
    # the boundary is halo, not content
    edge = (alpha > 0.0) & (alpha < 1.0)
    lum = 0.299 * fg[..., 2] + 0.587 * fg[..., 1] + 0.114 * fg[..., 0]
    alpha = np.where(edge & (lum > 170.0) & (alpha < 0.6), 0.0, alpha)

    # clamp blue spill on everything within 2 px of the transparent area (opaque pixels included)
    near = cv2.dilate((alpha == 0).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & (alpha > 0)
    cap = np.maximum(fg[..., 1], fg[..., 2])
    fg[..., 0] = np.where(near, np.minimum(fg[..., 0], cap), fg[..., 0])

    alpha = clean_specks(alpha)
    alpha = edge_fade(alpha)

    rgba = np.empty((CANVAS_H, CANVAS_W, 4), np.uint8)
    rgba[..., 0] = fg[..., 2]
    rgba[..., 1] = fg[..., 1]
    rgba[..., 2] = fg[..., 0]
    rgba[..., 3] = np.round(alpha * 255.0)
    rgba[rgba[..., 3] == 0, :3] = 0
    return rgba


def clean_specks(alpha: np.ndarray) -> np.ndarray:
    mask = (alpha > 0).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return alpha
    areas = stats[:, cv2.CC_STAT_AREA]
    peak = np.zeros(n, np.float32)
    np.maximum.at(peak, labels.ravel(), alpha.ravel())
    drop = (areas < 10) | ((areas < 40) & (peak < 0.45))
    drop[0] = False
    return np.where(drop[labels], 0.0, alpha)


_RAMP = None


def edge_fade(alpha: np.ndarray) -> np.ndarray:
    global _RAMP
    if _RAMP is None:
        x = np.minimum(np.arange(CANVAS_W), np.arange(CANVAS_W)[::-1])
        y = np.minimum(np.arange(CANVAS_H), np.arange(CANVAS_H)[::-1])
        rx = np.clip(x / EDGE_FADE, 0, 1)
        ry = np.clip(y / EDGE_FADE, 0, 1)
        _RAMP = (ry[:, None] * rx[None, :]).astype(np.float32)
    return alpha * _RAMP


# ---------------------------------------------------------------- blending helpers

def premul(rgba: np.ndarray) -> np.ndarray:
    f = rgba.astype(np.float32) / 255.0
    f[..., :3] *= f[..., 3:4]
    return f


def unpremul(p: np.ndarray) -> np.ndarray:
    a = p[..., 3:4]
    rgb = np.where(a > 1e-4, p[..., :3] / np.maximum(a, 1e-4), 0.0)
    out = np.concatenate([rgb, a], axis=2)
    return np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8)


def blend(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    """Premultiplied mix: t=0 -> a, t=1 -> b (no transparent dip in between)."""
    return unpremul(premul(a) * (1.0 - t) + premul(b) * t)


def smoothstep(t: float) -> float:
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- per clip

def read_frames(path: Path, end: int | None) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, fr = cap.read()
        if not ok or (end is not None and len(frames) >= end):
            break
        frames.append(fr)
    cap.release()
    return frames


def save_webp(rgba: np.ndarray, path: Path) -> None:
    Image.fromarray(rgba, "RGBA").save(path, format="WEBP", quality=90, method=4, exact=False)


def build_clip(args: tuple[str, dict, np.ndarray | None]) -> dict:
    clip_id, opt, idle_ref = args
    src = VIDEOS / opt["src"]
    raw = read_frames(src, opt.get("end"))
    if opt.get("fit_overhead"):
        raw = [fit_overhead(f, opt["fit_overhead"]) for f in raw]
    frames = [key_frame(to_canvas(f)) for f in raw]
    if opt.get("loop") and len(frames) > 2:
        # last frame repeats the first in a seamless loop: drop it to avoid a stutter
        if np.abs(frames[-1].astype(int) - frames[0].astype(int)).mean() < 6:
            frames = frames[:-1]
    if idle_ref is not None and not opt.get("loop"):
        if opt.get("ease_in", True):
            for i in range(min(EASE_IN, len(frames))):
                t = smoothstep((i + 1) / (EASE_IN + 1))
                frames[i] = blend(idle_ref, frames[i], t)
        if opt.get("ease_out", True):
            n = len(frames)
            for k in range(min(EASE_OUT, n)):
                i = n - EASE_OUT + k
                t = smoothstep((k + 1) / EASE_OUT)
                frames[i] = blend(frames[i], idle_ref, t)
    out = OUT / clip_id
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.webp"):
        old.unlink()
    for i, f in enumerate(frames):
        save_webp(f, out / f"{i:04d}.webp")
    alpha_any = np.max([f[..., 3] for f in frames], axis=0)
    ys, xs = np.where(alpha_any > 0)
    return {
        "id": clip_id, "frames": len(frames), "fps": FPS, "loop": bool(opt.get("loop")),
        "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) else None,
        "source": opt["src"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    # shared idle reference = first frame of the idle loop, keyed the same way
    idle_src = read_frames(VIDEOS / CLIPS["idle_hug_book"]["src"], 1)[0]
    idle_ref = key_frame(to_canvas(idle_src))
    Image.fromarray(idle_ref, "RGBA").save(OUT / "idle_reference.png")

    todo = [(cid, opt, idle_ref) for cid, opt in CLIPS.items() if not args.only or cid in args.only]
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}
    manifest.setdefault("clips", {})
    manifest.update({"canvas": [CANVAS_W, CANVAS_H], "fps": FPS, "scale": SCALE,
                     "stage_y": [STAGE_Y0, STAGE_Y1], "foot_y": int((1532 - STAGE_Y0) * SCALE)})
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for res in pool.map(build_clip, todo):
            manifest["clips"][res["id"]] = res
            print(f"{res['id']:18} {res['frames']:4} frames  bbox={res['bbox']}", flush=True)
    manifest_path.write_text(json.dumps(manifest, indent=1), "utf-8")
    print("manifest:", manifest_path)


if __name__ == "__main__":
    sys.exit(main())
