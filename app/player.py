"""Frame decoding and the 24 fps clip player.

Frames are lossy WebP sprites (648x852 canvas).  They are decoded on two
worker threads, resized with Pillow (alpha-correct) to the on-screen pixel
size and turned into premultiplied QImages.  The idle loop stays cached; every
other clip is streamed with a read-ahead window.

The player never cuts between unrelated poses.  Every clip starts and ends on
the shared idle pose, so idle -> action is a 4-frame premultiplied blend that
is visually a no-op, and an action that ends hands back to idle frame 0.
"""
from __future__ import annotations

import itertools
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter

from .config import FRAMES_DIR

IDLE = "idle_hug_book"
READ_AHEAD = 30
THUMB = (27, 36)


class FrameStore:
    def __init__(self, scale: float, dpr: float):
        manifest = json.loads((FRAMES_DIR / "manifest.json").read_text("utf-8"))
        self.canvas = tuple(manifest["canvas"])
        self.fps = manifest.get("fps", 24)
        self.clips: dict = manifest["clips"]
        self._lock = threading.Lock()
        self._q: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        for i in range(2):
            threading.Thread(target=self._worker, name=f"decode-{i}", daemon=True).start()
        self._cache: dict[tuple[str, int], QImage] = {}
        self._pending: set[tuple[str, int]] = set()
        self._thumbs: dict[tuple[str, int], np.ndarray] = {}
        self._sync: dict[str, set[int]] = {}
        self._gen = 0
        self._holds: dict[tuple[str, int, int], float] = {}    # (clip, lo, hi) -> expiry (inf = always)
        self.pinned = {IDLE}
        self.set_size(scale, dpr)

    # ---- geometry -------------------------------------------------------
    def set_size(self, scale: float, dpr: float) -> None:
        w, h = self.canvas
        self.scale = scale
        self.dpr = dpr
        self.logical = QSize(round(w * scale), round(h * scale))
        self.px = (max(1, round(self.logical.width() * dpr)), max(1, round(self.logical.height() * dpr)))
        with self._lock:
            self._gen += 1
            self._cache.clear()
            self._pending.clear()
        for (clip, lo, hi) in list(getattr(self, "_holds", {})):
            self.request(clip, lo, hi - lo + 1, prio=1)

    def to_logical(self, canvas_xy: tuple[float, float]) -> tuple[float, float]:
        return canvas_xy[0] * self.scale, canvas_xy[1] * self.scale

    def has(self, clip: str) -> bool:
        return clip in self.clips

    def count(self, clip: str) -> int:
        return int(self.clips[clip]["frames"])

    # ---- decoding -------------------------------------------------------
    def get(self, clip: str, idx: int) -> QImage | None:
        with self._lock:
            return self._cache.get((clip, idx))

    def ready(self, clip: str, start: int, n: int) -> bool:
        with self._lock:
            return all((clip, i) in self._cache for i in range(start, min(start + n, self.count(clip))))

    def request(self, clip: str, start: int, n: int, loop: bool = False, end: int | None = None,
                prio: int = 1) -> None:
        """Queue frames for decoding.  prio 0 = needed to start a clip now, 1 = read-ahead, 2 = warm-up.
        Nearer frames always decode first within a priority."""
        total = end if end is not None else self.count(clip)
        with self._lock:
            gen = self._gen
            for k in range(n):
                i = start + k
                if i >= total:
                    if not loop:
                        break
                    i %= total
                key = (clip, i)
                if key in self._cache or key in self._pending:
                    continue
                self._pending.add(key)
                p = prio if k < 4 or prio == 2 else max(prio, 1)
                self._q.put((p, k, next(self._seq), clip, i, gen))

    def prefetch(self, clip: str, start: int = 0, n: int = 12, ttl: float | None = 20.0) -> None:
        """Decode frames of a clip that may play soon and keep them (ttl=None keeps them for good)."""
        self._holds[(clip, start, start + n - 1)] = float("inf") if ttl is None else time.monotonic() + ttl
        self.request(clip, start, n, prio=1)

    def _held(self, clip: str, i: int, now: float) -> bool:
        return any(c == clip and lo <= i <= hi and exp > now for (c, lo, hi), exp in self._holds.items())

    def warm(self, clip: str) -> None:
        self.request(clip, 0, 24, prio=1)
        self.request(clip, 24, self.count(clip) - 24, prio=2)

    def _worker(self) -> None:
        while True:
            _p, _k, _s, clip, idx, gen = self._q.get()
            if gen != self._gen:
                with self._lock:
                    self._pending.discard((clip, idx))
                continue
            self._decode(clip, idx, gen)

    def _decode(self, clip: str, idx: int, gen: int) -> None:
        key = (clip, idx)
        q = None
        try:
            r = QImageReader(str(FRAMES_DIR / clip / f"{idx:04d}.webp"))
            r.setScaledSize(QSize(*self.px))          # libwebp scales while decoding (area filter)
            img = r.read()
            if not img.isNull():
                q = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                q.setDevicePixelRatio(self.dpr)
                if clip in self.pinned or clip == "drag_loop":
                    th = q.scaled(THUMB[0], THUMB[1], Qt.AspectRatioMode.IgnoreAspectRatio,
                                  Qt.TransformationMode.FastTransformation)
                    th = th.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                    arr = np.frombuffer(th.constBits(), np.uint8).reshape(th.height(), th.bytesPerLine() // 4, 4)
                    self._thumbs[key] = arr[:, :THUMB[0]].astype(np.float32).copy()
        except Exception:  # missing/corrupt frame: leave a hole, player holds last image
            q = None
        with self._lock:
            self._pending.discard(key)
            if q is not None and gen == self._gen:
                self._cache[key] = q

    def trim(self, keep: dict[str, tuple[int, int]]) -> None:
        """Drop streamed frames outside the windows in `keep` (clip -> (lo, hi))."""
        now = time.monotonic()
        for k, exp in list(self._holds.items()):
            if exp <= now:
                del self._holds[k]
        with self._lock:
            for key in list(self._cache):
                clip, i = key
                if clip in self.pinned or self._held(clip, i, now):
                    continue
                win = keep.get(clip)
                if win is None or not (win[0] <= i <= win[1]):
                    del self._cache[key]

    # ---- sync points ----------------------------------------------------
    def sync_frames(self, clip: str) -> set[int]:
        """Frames of a loop clip whose pose is closest to its frame 0."""
        if clip in self._sync:
            return self._sync[clip]
        n = self.count(clip)
        thumbs = [self._thumbs.get((clip, i)) for i in range(n)]
        if any(t is None for t in thumbs):
            return {0}
        ref = thumbs[0]
        d = np.array([float(np.abs(t - ref).mean()) for t in thumbs])
        thr = max(float(np.percentile(d[1:], 15)), 1.0)
        s = {i for i in range(n) if d[i] <= thr}
        s.add(0)
        self._sync[clip] = s
        return s


def _px(img: QImage) -> np.ndarray:
    if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())


def mix(a: QImage, b: QImage, t: float) -> QImage:
    """Premultiplied crossfade a*(1-t) + b*t, exact per channel.

    (QPainter's Plus mode with opacity does NOT add up to full alpha: a mid-fade frame came out
    ~75% opaque, so the pet flashed see-through at every transition.)"""
    if a.size() != b.size():
        return b
    k = int(round(max(0.0, min(1.0, t)) * 256))
    pa, pb = _px(a), _px(b)
    if pa.shape != pb.shape:
        return b
    out = ((pa.astype(np.uint16) * (256 - k) + pb.astype(np.uint16) * k + 128) >> 8).astype(np.uint8)
    h, bpl = out.shape
    img = QImage(out.data, b.width(), h, bpl, QImage.Format.Format_ARGB32_Premultiplied).copy()
    img.setDevicePixelRatio(b.devicePixelRatio())
    return img


@dataclass
class Track:
    clip: str
    start: int = 0
    end: int = 0                  # exclusive
    loop: bool = False
    blend: int = 4
    when: str = "now"             # now | sync | end
    max_wait: float = 1.2
    on_end: Callable[[], None] | None = None
    tag: str = ""
    idx: int = 0
    done: bool = False
    rate: float = 1.0             # playback speed (frames per step)
    hold: tuple[int, int] | None = None   # loop [a, b) inside the clip until released, then play out
    seam: int = 3                 # crossfade frames where a hold loop wraps
    frac: float = 0.0
    requested: float = field(default_factory=time.monotonic)


class Player(QObject):
    frame_changed = Signal()
    clip_started = Signal(str, str)     # clip, tag
    clip_ended = Signal(str, str)       # natural end of a non-loop clip

    def __init__(self, store: FrameStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.cur: Track | None = None
        self.pending: Track | None = None
        self.image: QImage | None = None
        self._blend_left = 0
        self._blend_total = 0
        self._blend_from: Track | None = None
        self._blend_snapshot: QImage | None = None
        self._acc = 0.0
        self._last = time.perf_counter()
        self._frame_dt = 1.0 / store.fps
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._paused = False

    # ---- public API -----------------------------------------------------
    def start(self) -> None:
        self.store.warm(IDLE)
        self.cur = self._make(IDLE, loop=True)
        self._last = time.perf_counter()
        self._timer.start(int(self._frame_dt * 1000 / 2))  # tick at 2x, step on time

    def pause(self, paused: bool) -> None:
        self._paused = paused
        if paused:
            self._timer.stop()
        else:
            self._last = time.perf_counter()
            self._acc = 0.0
            self._timer.start(int(self._frame_dt * 1000 / 2))

    @property
    def clip(self) -> str:
        return self.cur.clip if self.cur else IDLE

    @property
    def tag(self) -> str:
        return self.cur.tag if self.cur else ""

    def is_idle(self) -> bool:
        return self.cur is None or (self.cur.clip == IDLE and self.pending is None)

    def play(self, clip: str, *, start: int = 0, end: int | None = None, loop: bool | None = None,
             blend: int = 4, when: str = "now", max_wait: float = 1.2,
             on_end: Callable[[], None] | None = None, tag: str = "", rate: float = 1.0,
             hold: tuple[int, int] | None = None) -> None:
        if not self.store.has(clip):
            if on_end:
                on_end()
            return
        self.pending = self._make(clip, start=start, end=end, loop=loop, blend=blend, when=when,
                                  max_wait=max_wait, on_end=on_end, tag=tag, rate=rate, hold=hold)
        self.store.request(clip, start, 8, end=self.pending.end, prio=0)

    def idle(self, when: str = "now", blend: int = 4) -> None:
        self.play(IDLE, loop=True, when=when, blend=blend, tag="idle")

    def release_hold(self) -> None:
        """Let a held work loop run on into the clip's own ending."""
        if self.cur is not None and self.cur.hold is not None:
            self.cur.hold = None

    def cancel_pending(self) -> None:
        self.pending = None

    def reset_size(self, scale: float, dpr: float) -> None:
        self.store.set_size(scale, dpr)
        self.store.warm(IDLE)
        self.image = None
        self._blend_left = 0
        self._blend_snapshot = None

    # ---- internals ------------------------------------------------------
    def _make(self, clip, start=0, end=None, loop=None, **kw) -> Track:
        info = self.store.clips[clip]
        n = int(info["frames"])
        end = n if end is None else min(end, n)
        loop = bool(info.get("loop")) if loop is None else loop
        return Track(clip=clip, start=start, end=end, loop=loop, idx=start, **kw)

    def _tick(self) -> None:
        now = time.perf_counter()
        self._acc += now - self._last
        self._last = now
        if self._acc < self._frame_dt:
            return
        steps = min(int(self._acc / self._frame_dt), 3)
        self._acc -= steps * self._frame_dt
        if self._acc > self._frame_dt:      # fell far behind (sleep/resume): drop the debt
            self._acc = 0.0
        for _ in range(steps):
            self._step()
        self._compose()

    def _pending_due(self) -> bool:
        p, c = self.pending, self.cur
        if p is None:
            return False
        if not self.store.ready(p.clip, p.start, 3):
            return False
        if c is None or c.done or p.when == "now":
            return True
        waited = time.monotonic() - p.requested
        if c.loop:
            if p.when == "end" and c.clip != IDLE and waited < p.max_wait:
                return c.idx == c.start
            return c.idx in self.store.sync_frames(c.clip) or waited >= p.max_wait
        return False                         # non-loop current: switch at its natural end

    def _switch(self, blend: int) -> None:
        old = self.cur
        self.cur = self.pending
        self.pending = None
        self._blend_total = self._blend_left = max(0, blend)
        self._blend_from = None
        self._blend_snapshot = None
        if blend > 0 and old is not None:
            if old.clip == IDLE or self.store.ready(old.clip, old.idx + 1, blend):
                self._blend_from = Track(clip=old.clip, start=old.start, end=old.end, loop=old.loop, idx=old.idx)
            else:
                self._blend_snapshot = self.image
        self.clip_started.emit(self.cur.clip, self.cur.tag)

    def _step(self) -> None:
        if self._pending_due():
            self._switch(min(self.pending.blend, 2) if self.cur and self.cur.done else self.pending.blend)
            return
        c = self.cur
        if c is None or c.done:
            return
        c.frac += c.rate
        adv = int(c.frac)
        if adv <= 0:
            return
        nxt = c.idx + adv
        seam = False
        if c.hold is not None and nxt >= c.hold[1]:
            nxt, seam = c.hold[0], True
        elif nxt >= c.end:
            if c.loop:
                nxt = c.start
            else:
                self._finish(c)
                return
        if self.store.get(c.clip, nxt) is None:
            self.store.request(c.clip, nxt, READ_AHEAD, loop=c.loop, end=self._read_end(c))
            c.frac -= c.rate                 # hold the frame until it is decoded
            return
        c.frac -= adv
        c.idx = nxt
        if seam and c.seam > 0 and self.image is not None:
            # wrap of a held loop: dissolve from the last shown frame so the seam doesn't pop
            self._blend_from = None
            self._blend_snapshot = self.image
            self._blend_total = self._blend_left = c.seam + 1
        if self._blend_from is not None:
            b = self._blend_from
            b.idx = b.idx + 1 if b.idx + 1 < b.end else (b.start if b.loop else b.idx)
        if self._blend_left > 0:
            self._blend_left -= 1

    @staticmethod
    def _read_end(c: Track) -> int:
        return c.hold[1] if c.hold is not None else c.end

    def _finish(self, c: Track) -> None:
        c.done = True
        cb = c.on_end
        self.clip_ended.emit(c.clip, c.tag)
        if cb:
            cb()
        if self.pending is not None and self.pending is not c:
            if self.store.ready(self.pending.clip, self.pending.start, 3):
                self._switch(min(self.pending.blend, 2))
                return
            # hold the last frame until the next clip is decoded
            return
        self.pending = self._make(IDLE, loop=True, tag="idle")
        self._switch(0)

    def _compose(self) -> None:
        c = self.cur
        if c is None:
            return
        frame = self.store.get(c.clip, c.idx)
        if frame is None:
            return
        img = frame
        if self._blend_left > 0 and self._blend_total > 0:
            src = None
            if self._blend_from is not None:
                src = self.store.get(self._blend_from.clip, self._blend_from.idx)
            if src is None:
                src = self._blend_snapshot
            if src is not None and src.size() == frame.size():
                t = 1.0 - self._blend_left / (self._blend_total + 1)
                img = mix(src, frame, t)
        else:
            self._blend_from = None
            self._blend_snapshot = None
        self.image = img
        self.store.request(c.clip, c.idx + 1, READ_AHEAD, loop=c.loop, end=self._read_end(c))
        if self.pending is not None:
            self.store.request(self.pending.clip, self.pending.start, 8, end=self.pending.end, prio=0)
        if c.loop:
            win = (c.start, c.end)
        elif c.hold is not None:             # keep the whole loop decoded: no re-decoding every pass
            win = (min(c.hold[0], max(c.start, c.idx - 2)), max(c.hold[1], c.idx + READ_AHEAD + 2))
        else:
            win = (max(c.start, c.idx - 2), c.idx + READ_AHEAD + 2)
        keep = {c.clip: win}
        if self.pending is not None:
            keep[self.pending.clip] = (self.pending.start, self.pending.start + 12)
        if self._blend_from is not None:
            keep.setdefault(self._blend_from.clip, (self._blend_from.start, self._blend_from.end))
        self.store.trim(keep)
        self.frame_changed.emit()
