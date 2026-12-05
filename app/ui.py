"""Speech bubble, status capsule and the quota / token panel.

Everything is custom painted inside fixed-size translucent windows, so
appear / expand / chart-entrance animations never resize native windows.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import QWidget

from .config import FONT_FAMILY, ICON_PATH, Palette as P
from .lines import STATUS_TEXT
from .quota import fmt_reset, remaining
from .tokens import fmt_tokens

WORKING = {"prompt", "thinking", "writing", "read", "web", "edit", "run", "agent", "compact", "retry"}


def font(px: float, bold: bool = False) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPixelSize(max(1, round(px)))
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def qc(hex_: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def overlay_flags(click_through: bool) -> Qt.WindowType:
    f = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint
         | Qt.WindowType.NoDropShadowWindowHint)
    if click_through:
        f |= Qt.WindowType.WindowTransparentForInput
    return f


def anim(parent, ms: int, cb, curve=QEasingCurve.Type.OutCubic) -> QVariantAnimation:
    a = QVariantAnimation(parent)
    a.setDuration(ms)
    a.setEasingCurve(curve)
    a.valueChanged.connect(cb)
    return a


def level_color(rem: float | None) -> QColor:
    if rem is None:
        return qc(P.ink_faint)
    if rem < 10:
        return qc(P.danger)
    if rem < 25:
        return qc(P.amber)
    return qc(P.orange)


def pct_text(rem: float | None) -> str:
    if rem is None:
        return "—"
    if 0 < rem < 1:
        return "<1"
    if 99 < rem < 100:
        return "99"
    return str(int(round(rem)))


# ---------------------------------------------------------------------------
class SpeechBubble(QWidget):
    MAXW = 236
    PAD = 11
    TAIL = 8
    MARGIN = 6

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(overlay_flags(True))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._text = ""
        self._prog = 0.0
        self._anchor = QPoint()
        self._f = font(13)
        self._a = anim(self, 240, self._set_prog)
        self._a.finished.connect(self._anim_done)
        self._hide = QTimer(self, singleShot=True, timeout=self.dismiss)
        self.until = 0.0

    def _set_prog(self, v) -> None:
        self._prog = float(v)
        self.update()

    def _anim_done(self) -> None:
        if self._prog <= 0.001:
            self.hide()

    def say(self, text: str, anchor: QPoint, ms: int = 4200) -> None:
        self._text = text
        fm = QFontMetrics(self._f)
        br = fm.boundingRect(QRect(0, 0, self.MAXW - 2 * self.PAD, 400),
                             Qt.TextFlag.TextWordWrap, text)
        w = max(br.width(), 24) + 2 * self.PAD + 2 * self.MARGIN
        h = br.height() + 2 * self.PAD - 4 + self.TAIL + 2 * self.MARGIN
        self.setFixedSize(w, h)
        self.reanchor(anchor)
        self.until = time.monotonic() + ms / 1000
        self._hide.start(ms)
        if not self.isVisible():
            self._prog = 0.0
            self.show()
        self._a.stop()
        self._a.setStartValue(self._prog)
        self._a.setEndValue(1.0)
        self._a.setDuration(240)
        self._a.start()
        self.update()

    def busy(self) -> bool:
        return self.isVisible() and time.monotonic() < self.until

    def reanchor(self, anchor: QPoint) -> None:
        self._anchor = anchor
        x = anchor.x() - self.width() // 2
        y = anchor.y() - self.height() + self.MARGIN
        scr = self.screen().availableGeometry() if self.screen() else None
        if scr is not None:
            x = min(max(x, scr.left() + 2), scr.right() - self.width() - 2)
            y = max(y, scr.top() + 2)
        self.move(x, y)

    def dismiss(self) -> None:
        if not self.isVisible():
            return
        self.until = 0.0
        self._a.stop()
        self._a.setStartValue(self._prog)
        self._a.setEndValue(0.0)
        self._a.setDuration(200)
        self._a.start()

    def paintEvent(self, _e) -> None:
        if self._prog <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self._prog)
        p.translate(0, (1 - self._prog) * 6)
        m = self.MARGIN
        body = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m - self.TAIL)
        tip_x = min(max(self._anchor.x() - self.x(), body.left() + 16), body.right() - 16)
        path = QPainterPath()
        path.addRoundedRect(body, 12, 12)
        tail = QPainterPath()
        tail.moveTo(tip_x - 7, body.bottom() - 1)
        tail.lineTo(tip_x, body.bottom() + self.TAIL)
        tail.lineTo(tip_x + 7, body.bottom() - 1)
        tail.closeSubpath()
        path = path.united(tail)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(P.ink, 0.10))
        p.drawPath(path.translated(0, 2))
        p.setBrush(qc(P.paper))
        p.setPen(QPen(qc(P.paper_edge), 1))
        p.drawPath(path)
        p.setPen(qc(P.ink))
        p.setFont(self._f)
        p.drawText(body.adjusted(self.PAD, self.PAD - 2, -self.PAD, -self.PAD + 2),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
def smooth_path(pts: list[QPointF]) -> QPainterPath:
    """Monotone cubic (Fritsch-Carlson) through the points: no overshoot below zero."""
    path = QPainterPath()
    n = len(pts)
    if n == 0:
        return path
    path.moveTo(pts[0])
    if n < 3:
        for q in pts[1:]:
            path.lineTo(q)
        return path
    xs = [q.x() for q in pts]
    ys = [q.y() for q in pts]
    d = [(ys[i + 1] - ys[i]) / ((xs[i + 1] - xs[i]) or 1e-6) for i in range(n - 1)]
    m = [d[0]] + [0.0] * (n - 2) + [d[-1]]
    for i in range(1, n - 1):
        m[i] = 0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        s = a * a + b * b
        if s > 9:
            t = 3 / math.sqrt(s)
            m[i], m[i + 1] = t * a * d[i], t * b * d[i]
    for i in range(n - 1):
        h = xs[i + 1] - xs[i]
        path.cubicTo(QPointF(xs[i] + h / 3, ys[i] + m[i] * h / 3),
                     QPointF(xs[i + 1] - h / 3, ys[i + 1] - m[i + 1] * h / 3), pts[i + 1])
    return path


def fmt_reset_short(ts: float | None) -> str:
    if not ts:
        return ""
    sec = ts - time.time()
    if sec <= 0:
        return "等待刷新"
    m = int(sec // 60)
    if m < 60:
        return f"{max(m, 1)} 分后重置"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} 时 {m} 分后重置"
    d, h = divmod(h, 24)
    return f"{d} 天 {h} 时后重置"


class InfoCard(QWidget):
    """Always-on card above (or below) the pet, like the Codex pet's island.

    Collapsed: status line + remaining 5-hour / weekly quota.  Click to expand in
    place into the detail view (quota with reset times, token charts).  The
    window is a fixed transparent canvas; the morph is painted, transparent
    pixels let clicks through to the desktop.
    """
    refresh_requested = Signal()
    range_changed = Signal(str)
    expanded_changed = Signal(bool)
    context_menu = Signal(QPoint)

    EW = 340              # expanded card width
    CW, CH = 276, 88      # collapsed card size
    WIN_W = EW + 20
    PAD = 18
    WEEK = "一二三四五六日"

    def __init__(self, settings):
        super().__init__(None)
        self.settings = settings
        self.setWindowFlags(overlay_flags(False))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.quota: dict = {"status": "loading"}
        self.tokens: dict = {}
        self.state, self.state_info = "idle", {}
        self.speed: float | None = None
        self.speed_at = 0.0
        self.range = settings.token_range if settings.token_range in ("24h", "7d", "30d") else "7d"
        self.side = "above"
        self._anchor_x = self.WIN_W / 2
        self._e = 0.0                 # 0 collapsed .. 1 expanded
        self._target = 0.0
        self._chart = 0.0
        self._bars = 1.0
        self._hover_idx: int | None = None
        self._hover_btn: str | None = None
        self._hover_card = False
        self._phase = 0.0
        self._ea = anim(self, 300, self._set_e)
        self._ea.finished.connect(self._e_done)
        self._ca = anim(self, 620, self._set_chart)
        self._qa = anim(self, 420, self._set_bars)
        self._refresh_spin = 0.0
        self._spin_timer = QTimer(self, interval=30, timeout=self._spin)
        self._clock = QTimer(self, interval=1000, timeout=self.update)
        self._dots = QTimer(self, interval=40, timeout=self._tick_dots)
        self._hits: dict[str, QRectF] = {}
        self._chart_rect = QRectF()
        self.collapsed_at = 0.0
        self._avatar = self._load_avatar()
        self.setFixedSize(self.WIN_W, self._win_h())
        self._clock.start()

    def _load_avatar(self) -> QImage | None:
        img = QImage(str(ICON_PATH))
        if img.isNull():
            return None
        side = min(img.width(), img.height())
        img = img.copy((img.width() - side) // 2, 0, side, side)
        return img.scaled(96, 96, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

    # ---- geometry --------------------------------------------------------------
    def _expanded_h(self) -> int:
        q = self.quota
        if q.get("status") != "ok":
            qh = 22 + 68
        else:
            rows = sum(1 for k in ("five_hour", "seven_day") if q.get(k)) + len(q.get("extra", [])[:2])
            qh = 22 + 57 * rows + (14 if q.get("stale") else 0)
        return 390 + qh

    def _win_h(self) -> int:
        return self._expanded_h() + 16

    def _collapsed_rect(self) -> QRectF:
        x = min(max(self._anchor_x - self.CW / 2, 4), self.WIN_W - self.CW - 4)
        y = self.height() - 8 - self.CH if self.side == "above" else 6
        return QRectF(x, y, self.CW, self.CH)

    def _expanded_rect(self) -> QRectF:
        h = self._expanded_h()
        x = min(max(self._anchor_x - self.EW / 2, 4), self.WIN_W - self.EW - 4)
        y = self.height() - 8 - h if self.side == "above" else 6
        return QRectF(x, y, self.EW, h)

    def _card_rect(self) -> QRectF:
        c, e, t = self._collapsed_rect(), self._expanded_rect(), self._e
        return QRectF(c.left() + (e.left() - c.left()) * t, c.top() + (e.top() - c.top()) * t,
                      c.width() + (e.width() - c.width()) * t, c.height() + (e.height() - c.height()) * t)

    def place(self, pet_rect: QRect, head_top: QPoint) -> None:
        scr = self.screen() or QGuiApplication.screenAt(head_top)
        g = (scr or QGuiApplication.primaryScreen()).availableGeometry()
        need = self._expanded_h() + 10
        if self._e == 0 and self._target == 0:        # pick a side only while collapsed
            room_above = head_top.y() - g.top()
            room_below = g.bottom() - pet_rect.bottom()
            self.side = "above" if room_above >= need or room_above >= room_below else "below"
        x = head_top.x() - self.WIN_W // 2
        x = min(max(x, g.left() - 4), g.right() - self.WIN_W + 4)
        self._anchor_x = head_top.x() - x
        if self.side == "above":
            y = head_top.y() + 10 - self.height()
        else:
            y = pet_rect.bottom() - 10
        self.move(int(x), int(y))
        self.update()

    def bubble_anchor(self) -> QPoint:
        r = self._card_rect()
        return self.mapToGlobal(QPoint(int(r.center().x()), int(r.top()) - 2))

    # ---- data ------------------------------------------------------------------
    def _fit(self) -> None:
        h = self._win_h()
        if h != self.height():
            if self.side == "above":
                bottom = self.y() + self.height()
                self.setFixedSize(self.WIN_W, h)
                self.move(self.x(), bottom - h)
            else:
                self.setFixedSize(self.WIN_W, h)

    def set_quota(self, q: dict) -> None:
        first = self.quota.get("status") != "ok" and q.get("status") == "ok"
        self.quota = q
        self._fit()
        self._spin_timer.stop()
        self._refresh_spin = 0.0
        if first:
            self._start(self._qa, 0.0)
        self.update()

    def set_tokens(self, t: dict) -> None:
        self.tokens = t or {}
        self.update()

    def set_state(self, state: str, info: dict) -> None:
        self.state, self.state_info = state, info or {}
        self._sync_dots()
        self.update()

    def set_speed(self, v: float) -> None:
        self.speed, self.speed_at = v, time.monotonic()

    # ---- expand / collapse ---------------------------------------------------------
    def is_expanded(self) -> bool:
        return self._target > 0.5

    def expand(self) -> None:
        if self._target == 1.0:
            return
        self._target = 1.0
        self.raise_()
        self.activateWindow()
        self._start(self._ea, self._e, 1.0, 300)
        self.expanded_changed.emit(True)
        self._sync_dots()

    def collapse(self) -> None:
        if self._target == 0.0:
            return
        self._target = 0.0
        self.collapsed_at = time.monotonic()
        self._hover_idx = None
        self._start(self._ea, self._e, 0.0, 240)
        self.expanded_changed.emit(False)

    def toggle(self) -> None:
        if self.is_expanded():
            self.collapse()
        elif time.monotonic() - self.collapsed_at > 0.35:
            self.expand()

    def _start(self, a: QVariantAnimation, start: float, end: float = 1.0, ms: int | None = None) -> None:
        a.stop()
        a.setStartValue(float(start))
        a.setEndValue(float(end))
        if ms:
            a.setDuration(ms)
        a.start()

    def _e_done(self) -> None:
        if self._target == 1.0:
            self._start(self._ca, 0.0)
            self._start(self._qa, 0.0)
        self._sync_dots()

    def _set_e(self, v) -> None:
        self._e = float(v)
        self.update()

    def _set_chart(self, v) -> None:
        self._chart = float(v)
        self.update()

    def _set_bars(self, v) -> None:
        self._bars = float(v)
        self.update()

    def _spin(self) -> None:
        self._refresh_spin = (self._refresh_spin + 12) % 360
        self.update()

    def _sync_dots(self) -> None:
        if self.state in WORKING and self.isVisible() and self._target == 0.0:
            if not self._dots.isActive():
                self._dots.start()
        else:
            self._dots.stop()

    def _tick_dots(self) -> None:
        self._phase = (self._phase + 0.04 * 2 * math.pi / 1.2) % (2 * math.pi)
        self.update(self._collapsed_rect().toAlignedRect())

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._sync_dots()

    def hideEvent(self, e) -> None:
        self._dots.stop()
        super().hideEvent(e)

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow() and self._e > 0.9:
            self.collapse()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.collapse()

    # ---- input ---------------------------------------------------------------------
    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        on_card = self._card_rect().contains(pos)
        hb = next((k for k, r in self._hits.items() if r.contains(pos)), None) if self._e >= 0.99 else None
        idx = None
        if self._e >= 0.99 and self._chart_rect.contains(pos):
            n = self._series_len()
            if n:
                idx = max(0, min(n - 1, int((pos.x() - self._chart_rect.left()) / self._chart_rect.width() * n)))
        if hb != self._hover_btn or idx != self._hover_idx or on_card != self._hover_card:
            self._hover_btn, self._hover_idx, self._hover_card = hb, idx, on_card
            clickable = hb or (on_card and self._target == 0.0)
            self.setCursor(Qt.CursorShape.PointingHandCursor if clickable else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _e) -> None:
        self._hover_btn = self._hover_idx = None
        self._hover_card = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.RightButton and self._card_rect().contains(e.position()):
            self.context_menu.emit(e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton or not self._card_rect().contains(e.position()):
            return
        if self._target == 0.0:
            self.toggle()
            return
        if self._e < 0.99:
            return
        hit = next((k for k, r in self._hits.items() if r.contains(e.position())), None)
        if hit == "close":
            self.collapse()
        elif hit == "refresh":
            self._spin_timer.start()
            QTimer.singleShot(8000, self._spin_timer.stop)
            self.refresh_requested.emit()
        elif hit in ("24h", "7d", "30d", "today"):
            rng = "24h" if hit == "today" else hit
            if rng != self.range:
                self.range = rng
                self.range_changed.emit(rng)
                self._start(self._ca, 0.0)

    # ---- painting ----------------------------------------------------------------------
    def _series(self) -> tuple[list[int], list[str]]:
        t = self.tokens
        if not t or "days30" not in t:
            return [], []
        if self.range == "24h":
            vals = list(t["hours24"])
            start = datetime.fromtimestamp(t["hours24_start"])
            labels = [(start + timedelta(hours=i)).strftime("%H:00") for i in range(24)]
            return vals, labels
        days = list(t["days30"])
        start = datetime.fromtimestamp(t["days30_start"]).date()
        dates = [start + timedelta(days=i) for i in range(30)]
        if self.range == "7d":
            days, dates = days[-7:], dates[-7:]
        labels = [f"{d.month}/{d.day} 周{self.WEEK[d.weekday()]}" for d in dates]
        return days, labels

    def _series_len(self) -> int:
        return len(self._series()[0])

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        e = self._e
        r = self._card_rect()
        rad = 14 + 2 * e
        shadow = QPainterPath()
        shadow.addRoundedRect(r.adjusted(-1, 1, 1, 4), rad + 2, rad + 2)
        p.fillPath(shadow, qc(P.ink, 0.10))
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, qc(P.paper if not (self._hover_card and self._target == 0.0) else "#FFFBF6"))
        p.setPen(QPen(qc(P.paper_edge), 1))
        p.drawPath(path)
        p.setClipPath(path)
        self._hits = {}
        if e < 0.6:
            p.save()
            p.setOpacity(1.0 - e / 0.6)
            c = self._collapsed_rect()
            # keep the collapsed content glued to the anchored edge while the card grows
            dy = (r.bottom() - c.bottom()) if self.side == "above" else (r.top() - c.top())
            dx = r.center().x() - c.center().x()
            self._paint_compact(p, c.translated(dx, dy))
            p.restore()
        if e > 0.3:
            p.save()
            p.setOpacity(min(1.0, (e - 0.3) / 0.7))
            self._paint_content(p, self._expanded_rect())
            p.restore()
        p.end()

    def _status_text(self) -> str:
        st = self.state
        txt = STATUS_TEXT.get(st, st)
        det = self.state_info.get("detail")
        if det and st in ("read", "edit", "run", "agent", "web", "ask"):
            txt += f" · {det}"
        if self.speed and time.monotonic() - self.speed_at < 90 and st in WORKING:
            txt += f" · {self.speed:.0f} tok/s"
        return txt

    def _paint_compact(self, p: QPainter, c: QRectF) -> None:
        L, R = c.left() + 14, c.right() - 14
        y = c.top() + 10
        st = self.state
        # status dot / dots
        if st in WORKING:
            for i in range(3):
                dyy = math.sin(self._phase - i * 0.9) * 2.0
                a = 0.5 + 0.5 * (0.5 + 0.5 * math.sin(self._phase - i * 0.9))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(P.orange, a))
                p.drawEllipse(QPointF(L + 2.5 + i * 6, y + 9 + dyy), 2.2, 2.2)
            tx = L + 22
        else:
            col = {"done": P.green, "ask": P.amber, "error": P.danger}.get(st, P.ink_faint)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(col))
            p.drawEllipse(QPointF(L + 4, y + 9), 4, 4)
            tx = L + 14
        right = ""
        if st in WORKING and self.state_info.get("turn_start"):
            sec = int(time.time() - self.state_info["turn_start"])
            right = f"{sec // 60}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}h{sec % 3600 // 60:02d}"
        elif self.tokens.get("today") is not None:
            right = "今日 " + fmt_tokens(self.tokens["today"])
        fm_r = QFontMetrics(font(11.5))
        rw = fm_r.horizontalAdvance(right) + 6 if right else 0
        p.setFont(font(12.5))
        p.setPen(qc(P.ink))
        fm = QFontMetrics(font(12.5))
        p.drawText(QRectF(tx, y, R - tx - rw, 18), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self._status_text(), Qt.TextElideMode.ElideRight, int(R - tx - rw)))
        if right:
            p.setFont(font(11.5))
            p.setPen(qc(P.ink_soft))
            p.drawText(QRectF(R - rw, y, rw, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right)
        y += 26
        q = self.quota
        if q.get("status") != "ok":
            msg = {"loading": "正在查询剩余额度…", "login": "登录 Claude Code CLI 后显示剩余额度",
                   "unavailable": "当前登录方式没有订阅额度", "no_cli": "没找到 Claude Code CLI",
                   "error": "额度暂时没取到，稍后重试"}.get(q.get("status"), "额度未知")
            p.setFont(font(12))
            p.setPen(qc(P.ink_soft))
            p.drawText(QRectF(L, y, R - L, c.bottom() - y - 8), Qt.AlignmentFlag.AlignCenter, msg)
            return
        cols = [("5 小时剩余", q.get("five_hour")), ("本周剩余", q.get("seven_day"))]
        gap = 14
        cw = (R - L - gap) / 2
        for i, (label, w) in enumerate(cols):
            x0 = L + i * (cw + gap)
            rem = remaining(w)
            p.setFont(font(11))
            p.setPen(qc(P.ink_soft))
            p.drawText(QRectF(x0, y, cw, 16), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(font(14.5, True))
            p.setPen(level_color(rem) if rem is not None and rem < 25 else qc(P.ink))
            p.drawText(QRectF(x0, y - 1, cw, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       "—" if rem is None else f"{pct_text(rem)}%")
            bar = QRectF(x0, y + 21, cw, 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.track))
            p.drawRoundedRect(bar, 2.5, 2.5)
            if rem:
                p.setBrush(level_color(rem))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(5.0, bar.width() * rem / 100 * self._bars),
                                         bar.height()), 2.5, 2.5)
            p.setFont(font(10.5))
            p.setPen(qc(P.ink_faint))
            p.drawText(QRectF(x0, y + 29, cw, 14), Qt.AlignmentFlag.AlignVCenter,
                       fmt_reset_short(w.get("resets_at")) if w else "")

    def _btn(self, p: QPainter, key: str, r: QRectF) -> None:
        self._hits[key] = r
        if self._hover_btn == key:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.track))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)

    def _paint_content(self, p: QPainter, card: QRectF) -> None:
        L = card.left() + self.PAD
        R = card.right() - self.PAD
        y = card.top() + 16
        # header -------------------------------------------------------------
        av = QRectF(L, y, 34, 34)
        if self._avatar is not None:
            clip = QPainterPath()
            clip.addEllipse(av)
            p.save()
            p.setClipPath(clip, Qt.ClipOperation.IntersectClip)
            p.drawImage(av, self._avatar)
            p.restore()
        p.setPen(QPen(qc(P.orange_soft), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(av)
        p.setPen(qc(P.ink))
        p.setFont(font(15, True))
        p.drawText(QRectF(L + 44, y - 1, 200, 20), Qt.AlignmentFlag.AlignVCenter, "Claude Code")
        plan = self.quota.get("plan")
        sub = {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise"}.get(str(plan).lower(), "")
        p.setFont(font(11.5))
        p.setPen(qc(P.ink_soft))
        p.drawText(QRectF(L + 44, y + 18, 220, 16), Qt.AlignmentFlag.AlignVCenter,
                   (f"{sub} 订阅 · " if sub else "") + "桌面版 Code")
        # buttons
        rb = QRectF(R - 58, y + 3, 28, 28)
        cb = QRectF(R - 26, y + 3, 28, 28)
        self._btn(p, "refresh", rb)
        self._btn(p, "close", cb)
        p.setPen(QPen(qc(P.ink_soft), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        ar = rb.adjusted(8, 8, -8, -8)
        p.save()
        p.translate(ar.center())
        p.rotate(-self._refresh_spin)
        half = ar.width() / 2
        p.drawArc(QRectF(-half, -half, 2 * half, 2 * half), 60 * 16, 280 * 16)
        a0 = math.radians(60)
        tip = QPointF(math.cos(a0) * half, -math.sin(a0) * half)
        head = QPainterPath(tip + QPointF(3.6, 0.6))
        head.lineTo(tip + QPointF(-1.2, -3.4))
        head.lineTo(tip + QPointF(-0.6, 3.0))
        head.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(P.ink_soft))
        p.drawPath(head)
        p.restore()
        p.setPen(QPen(qc(P.ink_soft), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        cr = cb.adjusted(9, 11, -9, -11)
        chev = QPainterPath()
        if self.side == "above":          # card grew upward -> collapse points down
            chev.moveTo(cr.left(), cr.top() + 1)
            chev.lineTo(cr.center().x(), cr.bottom() - 1)
            chev.lineTo(cr.right(), cr.top() + 1)
        else:
            chev.moveTo(cr.left(), cr.bottom() - 1)
            chev.lineTo(cr.center().x(), cr.top() + 1)
            chev.lineTo(cr.right(), cr.bottom() - 1)
        p.drawPath(chev)
        y += 46
        # status line ----------------------------------------------------------
        st = self.state
        dot = {"done": P.green, "ask": P.amber, "error": P.danger, "idle": P.ink_faint}.get(st, P.orange)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(dot))
        p.drawEllipse(QPointF(L + 4, y + 9), 4, 4)
        info = self.state_info
        txt = STATUS_TEXT.get(st, st)
        if info.get("detail") and st in ("read", "edit", "run", "agent", "web", "ask"):
            txt += f" · {info['detail']}"
        proj = info.get("cwd")
        if proj:
            txt += f"   {proj.replace(chr(92), '/').rstrip('/').split('/')[-1]}"
        p.setPen(qc(P.ink))
        p.setFont(font(12.5))
        fm = QFontMetrics(font(12.5))
        right_txt = ""
        if st in WORKING and info.get("turn_start"):
            sec = int(time.time() - info["turn_start"])
            right_txt = f"{sec // 60}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}h{sec % 3600 // 60:02d}"
        p.drawText(QRectF(L + 14, y, R - L - 60, 18), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(txt, Qt.TextElideMode.ElideRight, int(R - L - 70)))
        if right_txt:
            p.setPen(qc(P.ink_soft))
            p.drawText(QRectF(R - 60, y, 60, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)
        y += 30
        self._divider(p, L, R, y)
        y += 14
        y = self._paint_quota(p, L, R, y)
        y += 6
        self._divider(p, L, R, y)
        y += 14
        y = self._paint_tokens(p, L, R, y, card.bottom() - 34)
        # footer
        p.setFont(font(11))
        p.setPen(qc(P.ink_faint))
        parts = []
        if self.speed and time.monotonic() - self.speed_at < 600:
            parts.append(f"最近输出 ≈ {self.speed:.0f} tok/s（估算）")
        q = self.quota
        if q.get("fetched"):
            parts.append("额度更新于 " + datetime.fromtimestamp(q["fetched"]).strftime("%H:%M"))
        p.drawText(QRectF(L, card.bottom() - 28, R - L, 16), Qt.AlignmentFlag.AlignVCenter, "  ·  ".join(parts))

    def _divider(self, p, L, R, y) -> None:
        p.setPen(QPen(qc(P.paper_edge), 1))
        p.drawLine(QPointF(L, y), QPointF(R, y))

    def _paint_quota(self, p: QPainter, L: float, R: float, y: float) -> float:
        q = self.quota
        status = q.get("status")
        p.setFont(font(12, True))
        p.setPen(qc(P.ink_soft))
        p.drawText(QRectF(L, y, 120, 16), Qt.AlignmentFlag.AlignVCenter, "额度")
        y += 22
        if status != "ok":
            msg = {
                "loading": "正在向 Claude Code 查询额度…",
                "login": "独立 Claude Code CLI 还没登录。在终端运行 claude auth login 登录一次，之后这里会显示 5 小时和每周额度。",
                "unavailable": "当前登录方式没有订阅额度（API Key 或第三方平台）。",
                "no_cli": "没找到独立的 Claude Code CLI（claude.exe），额度暂时无法显示。",
                "error": "暂时没拿到额度，稍后会自动重试。",
            }.get(status, "额度未知")
            box = QRectF(L, y, R - L, 60)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.track, 0.7))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(qc(P.ink_soft))
            p.setFont(font(12))
            p.drawText(box.adjusted(12, 6, -12, -6), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter, msg)
            return y + 68
        rows = [("5 小时剩余", q.get("five_hour")), ("本周剩余", q.get("seven_day"))]
        rows += [(x["label"] + "剩余", x) for x in q.get("extra", [])[:2]]
        for label, w in rows:
            if w is None:
                continue
            rem = remaining(w)
            p.setFont(font(12.5))
            p.setPen(qc(P.ink))
            p.drawText(QRectF(L, y, 160, 18), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(font(15, True))
            p.setPen(level_color(rem) if rem is not None and rem < 25 else qc(P.ink))
            p.drawText(QRectF(R - 90, y - 1, 90, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       "—" if rem is None else f"{pct_text(rem)}%")
            y += 22
            bar = QRectF(L, y, R - L, 7)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.track))
            p.drawRoundedRect(bar, 3.5, 3.5)
            if rem:
                fw = max(7.0, bar.width() * rem / 100 * self._bars)
                g = QLinearGradient(bar.topLeft(), bar.topRight())
                col = level_color(rem)
                g.setColorAt(0, col.lighter(118))
                g.setColorAt(1, col)
                p.setBrush(QBrush(g))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), fw, bar.height()), 3.5, 3.5)
            y += 11
            p.setFont(font(11))
            p.setPen(qc(P.ink_faint))
            p.drawText(QRectF(L, y, R - L, 16), Qt.AlignmentFlag.AlignVCenter,
                       fmt_reset(w.get("resets_at")) or "重置时间未知")
            y += 24
        if q.get("stale"):
            p.setFont(font(11))
            p.setPen(qc(P.amber))
            p.drawText(QRectF(L, y - 4, R - L, 14), Qt.AlignmentFlag.AlignVCenter, "最近一次刷新失败，显示的是上次的数据")
            y += 14
        return y

    def _paint_tokens(self, p: QPainter, L: float, R: float, y: float, bottom: float) -> float:
        t = self.tokens
        p.setFont(font(12, True))
        p.setPen(qc(P.ink_soft))
        p.drawText(QRectF(L, y, 120, 18), Qt.AlignmentFlag.AlignVCenter, "Token 用量")
        # range tabs
        tabs = [("24h", "24 小时"), ("7d", "7 天"), ("30d", "30 天")]
        x = R
        p.setFont(font(11.5))
        fm = QFontMetrics(font(11.5))
        for key, label in reversed(tabs):
            w = fm.horizontalAdvance(label) + 16
            r = QRectF(x - w, y - 1, w, 21)
            x -= w + 4
            self._hits[key] = r
            sel = key == self.range
            p.setPen(Qt.PenStyle.NoPen)
            if sel:
                p.setBrush(qc(P.orange))
                p.drawRoundedRect(r, 10.5, 10.5)
            elif self._hover_btn == key:
                p.setBrush(qc(P.track))
                p.drawRoundedRect(r, 10.5, 10.5)
            p.setPen(qc("#FFFFFF") if sel else qc(P.ink_soft))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
        y += 28
        # numbers row: today | selected range
        today_r = QRectF(L - 6, y - 4, (R - L) / 2, 44)
        self._hits["today"] = today_r
        if self._hover_btn == "today" or self.range == "24h":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.track, 0.8 if self._hover_btn == "today" else 0.45))
            p.drawRoundedRect(today_r, 10, 10)
        rng_total = {"24h": t.get("h24"), "7d": t.get("d7"), "30d": t.get("d30")}.get(self.range)
        rng_label = {"24h": "近 24 小时", "7d": "近 7 天", "30d": "近 30 天"}[self.range]
        for i, (lab, val) in enumerate((("今日", t.get("today")), (rng_label, rng_total))):
            cx = L + i * (R - L) / 2
            p.setFont(font(11))
            p.setPen(qc(P.ink_soft))
            p.drawText(QRectF(cx, y, 150, 14), Qt.AlignmentFlag.AlignVCenter, lab)
            p.setFont(font(19, True))
            p.setPen(qc(P.ink))
            p.drawText(QRectF(cx, y + 14, 150, 24), Qt.AlignmentFlag.AlignVCenter,
                       fmt_tokens(val) if val is not None else "—")
        y += 50
        chart = QRectF(L, y + 20, R - L, max(60.0, bottom - y - 42))
        self._chart_rect = chart
        vals, labels = self._series()
        if not vals:
            p.setFont(font(12))
            p.setPen(qc(P.ink_faint))
            p.drawText(chart, Qt.AlignmentFlag.AlignCenter, "统计中…")
            return chart.bottom()
        peak = max(vals) or 1
        p.setPen(QPen(qc(P.paper_edge), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(chart.left(), chart.top()), QPointF(chart.right(), chart.top()))
        p.setPen(QPen(qc(P.paper_edge), 1))
        p.drawLine(QPointF(chart.left(), chart.bottom()), QPointF(chart.right(), chart.bottom()))
        p.setFont(font(10))
        p.setPen(qc(P.ink_faint))
        p.drawText(QRectF(chart.right() - 140, chart.top() - 16, 140, 13),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"峰值 {fmt_tokens(peak)}")
        n = len(vals)
        step = chart.width() / n
        k = self._chart
        if self.range == "24h":
            pts = [QPointF(chart.left() + step * (i + 0.5), chart.bottom() - (v / peak) * (chart.height() - 6))
                   for i, v in enumerate(vals)]
            line = smooth_path(pts)
            area = QPainterPath(line)
            area.lineTo(pts[-1].x(), chart.bottom())
            area.lineTo(pts[0].x(), chart.bottom())
            area.closeSubpath()
            p.save()
            p.setClipRect(QRectF(chart.left(), chart.top() - 4, chart.width() * k, chart.height() + 8))
            g = QLinearGradient(chart.topLeft(), chart.bottomLeft())
            g.setColorAt(0, qc(P.orange, 0.32))
            g.setColorAt(1, qc(P.orange, 0.02))
            p.fillPath(area, QBrush(g))
            p.setPen(QPen(qc(P.orange), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(line)
            p.restore()
            if k < 1:
                pt = line.pointAtPercent(max(0.0, min(1.0, k)))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(P.orange))
                p.drawEllipse(pt, 3.5, 3.5)
            # hour ticks
            p.setFont(font(10))
            p.setPen(qc(P.ink_faint))
            for i in (0, 6, 12, 18):
                p.drawText(QRectF(chart.left() + step * i, chart.bottom() + 3, 50, 13), Qt.AlignmentFlag.AlignLeft,
                           labels[i][:2] + "时")
            p.drawText(QRectF(chart.right() - 40, chart.bottom() + 3, 40, 13), Qt.AlignmentFlag.AlignRight, "现在")
            if self._hover_idx is not None:
                hp = pts[self._hover_idx]
                p.setPen(QPen(qc(P.orange_deep, 0.5), 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(hp.x(), chart.top()), QPointF(hp.x(), chart.bottom()))
                p.setPen(QPen(qc("#FFFFFF"), 2))
                p.setBrush(qc(P.orange_deep))
                p.drawEllipse(hp, 4.5, 4.5)
        else:
            bw = max(2.0, step * (0.62 if n <= 7 else 0.6))
            for i, v in enumerate(vals):
                h = (v / peak) * (chart.height() - 6) * k
                r = QRectF(chart.left() + step * i + (step - bw) / 2, chart.bottom() - h, bw, h)
                today = i == n - 1
                col = qc(P.orange) if today else qc(P.orange_soft)
                if self._hover_idx == i:
                    col = qc(P.orange_deep)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                rad = min(bw / 2, 4.0)
                if h > 0.5:
                    p.drawRoundedRect(r, rad, rad)
            p.setFont(font(10))
            p.setPen(qc(P.ink_faint))
            idxs = range(n) if n <= 7 else [0, 7, 14, 21, n - 1]
            for i in idxs:
                lab = labels[i].split(" ")[1 if n <= 7 else 0]
                if i == n - 1:
                    lab = "今天"
                cx = chart.left() + step * (i + 0.5)
                p.drawText(QRectF(cx - 25, chart.bottom() + 3, 50, 13), Qt.AlignmentFlag.AlignHCenter, lab)
        if self._hover_idx is not None and self._hover_idx < n:
            i = self._hover_idx
            tip = f"{labels[i]}  {fmt_tokens(vals[i])}"
            if self.range == "24h":
                tip = f"{labels[i]}–{(int(labels[i][:2]) + 1) % 24:02d}:00  {fmt_tokens(vals[i])}"
            fm = QFontMetrics(font(11.5))
            tw = fm.horizontalAdvance(tip) + 16
            cx = chart.left() + step * (i + 0.5)
            tr = QRectF(min(max(cx - tw / 2, chart.left()), chart.right() - tw), chart.top() - 2, tw, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(P.capsule, 0.92))
            p.drawRoundedRect(tr, 8, 8)
            p.setPen(qc(P.capsule_text))
            p.setFont(font(11.5))
            p.drawText(tr, Qt.AlignmentFlag.AlignCenter, tip)
        return chart.bottom()
