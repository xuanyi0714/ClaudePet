"""The character window: paints the player's frames and turns raw mouse input
into pet gestures (click / double / rapid pokes / long press / head pat / drag + shake)."""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from .player import Player

# idle silhouette on the 648x852 canvas (from manifest bbox of idle_hug_book)
HEAD_BOX = (120, 160, 525, 430)
BODY_BOX = (99, 161, 543, 831)


class PetWindow(QWidget):
    clicked = Signal()
    double_clicked = Signal()
    rapid_clicked = Signal()
    long_pressed = Signal()
    head_hovered = Signal()
    drag_started = Signal()
    drag_ended = Signal(bool)           # shaken?
    shaking = Signal()                  # shaken hard enough while still held
    moved = Signal()
    context_menu = Signal(QPoint)

    DRAG_THRESHOLD = 6
    LONG_PRESS_MS = 650
    HOVER_MS = 1400

    def __init__(self, player: Player, on_top: bool = True):
        super().__init__(None)
        self.player = player
        self._apply_flags(on_top)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setWindowTitle("ClaudePet")
        self.setFixedSize(player.store.logical)

        self._press_global: QPoint | None = None
        self._press_offset = QPoint()
        self._dragging = False
        self._long_fired = False
        self._clicks: list[float] = []
        self._shake_axes = [[0, 0, 0], [0, 0, 0]]
        self._shake_flips: list[float] = []
        self.shaken = False

        self._settle = QTimer(self, singleShot=True, timeout=self._settle_clicks)
        self._long = QTimer(self, singleShot=True, timeout=self._fire_long)
        self._long.setInterval(self.LONG_PRESS_MS)
        self._hover = QTimer(self, singleShot=True, timeout=self.head_hovered.emit)
        self._hover.setInterval(self.HOVER_MS)

        player.frame_changed.connect(self.update)

    # ---- window ---------------------------------------------------------
    def _apply_flags(self, on_top: bool) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint)
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def set_on_top(self, on_top: bool) -> None:
        vis = self.isVisible()
        pos = self.pos()
        self._apply_flags(on_top)
        self.move(pos)
        if vis:
            self.show()

    def resync_size(self) -> None:
        self.setFixedSize(self.player.store.logical)
        self.update()

    def canvas_rect(self, box) -> QRect:
        s = self.player.store.scale
        x0, y0, x1, y1 = box
        return QRect(round(x0 * s), round(y0 * s), round((x1 - x0) * s), round((y1 - y0) * s))

    def head_top_global(self) -> QPoint:
        """Global point just above the head (center x)."""
        r = self.canvas_rect(HEAD_BOX)
        return self.mapToGlobal(QPoint(r.center().x(), r.top()))

    def place_default(self) -> None:
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.move(scr.right() - self.width() - 40, scr.bottom() - self.height() + 4)

    def clamp_to_screen(self) -> None:
        center = self.frameGeometry().center()
        scr = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        body = self.canvas_rect(BODY_BOX)
        x = min(max(self.x(), g.left() - body.left()), g.right() - body.right())
        y = min(max(self.y(), g.top() - body.top()), g.bottom() - self.height() + 4)
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def paintEvent(self, _ev) -> None:
        img = self.player.image
        if img is None:
            return
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.drawImage(0, 0, img)
        p.end()

    # ---- mouse ----------------------------------------------------------
    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.RightButton:
            self.context_menu.emit(ev.globalPosition().toPoint())
            return
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        self._hover.stop()
        self._press_global = ev.globalPosition().toPoint()
        self._press_offset = self._press_global - self.pos()
        self._dragging = False
        self._long_fired = False
        self._long.start()

    mouseDoubleClickEvent = mousePressEvent

    def mouseMoveEvent(self, ev) -> None:
        g = ev.globalPosition().toPoint()
        if self._press_global is not None and ev.buttons() & Qt.MouseButton.LeftButton:
            if not self._dragging and (g - self._press_global).manhattanLength() > self.DRAG_THRESHOLD:
                self._dragging = True
                self._long.stop()
                self._settle.stop()
                self._clicks.clear()
                self._shake_axes = [[0, g.x(), g.x()], [0, g.y(), g.y()]]
                self._shake_flips.clear()
                self.shaken = False
                self.drag_started.emit()
            if self._dragging:
                self.move(g - self._press_offset)
                self._track_shake(g)
                self.moved.emit()
            return
        # hover over the head = head pat
        if self.canvas_rect(HEAD_BOX).contains(ev.position().toPoint()):
            if not self._hover.isActive():
                self._hover.start()
        else:
            self._hover.stop()

    def leaveEvent(self, _ev) -> None:
        self._hover.stop()

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton or self._press_global is None:
            return
        self._long.stop()
        self._press_global = None
        if self._dragging:
            self._dragging = False
            self.clamp_to_screen()
            self.drag_ended.emit(self.shaken)
            return
        if self._long_fired:
            return
        now = time.monotonic()
        self._clicks = [t for t in self._clicks if now - t < 1.6] + [now]
        if len(self._clicks) >= 4:
            self._settle.stop()
            self._clicks.clear()
            self.rapid_clicked.emit()
            return
        self._settle.start(QApplication.doubleClickInterval())

    def _settle_clicks(self) -> None:
        n = len(self._clicks)
        self._clicks.clear()
        if n == 1:
            self.clicked.emit()
        elif n >= 2:
            self.double_clicked.emit()

    def _fire_long(self) -> None:
        if self._press_global is not None and not self._dragging:
            self._long_fired = True
            self._clicks.clear()
            self.long_pressed.emit()

    SHAKE_AMP = 36          # px the cursor must come back from a turning point to count as a swing
    SHAKE_SWINGS = 3        # turn-arounds ...
    SHAKE_WINDOW = 2.0      # ... within this many seconds

    def _track_shake(self, g: QPoint) -> None:
        """Count turn-arounds on each axis: a swing is a reversal of >= SHAKE_AMP px from the
        furthest point reached.  Fast wiggles cancel out in a net-displacement window, this doesn't."""
        now = time.monotonic()
        for axis, v in ((0, g.x()), (1, g.y())):
            st = self._shake_axes[axis]          # [direction, extreme, anchor]
            d, ext, anchor = st
            if d == 0:
                if abs(v - anchor) >= self.SHAKE_AMP // 2:
                    st[0], st[1] = (1 if v > anchor else -1), v
                continue
            if (v - ext) * d > 0:
                st[1] = v                        # still going the same way: push the extreme
            elif abs(ext - v) >= self.SHAKE_AMP:
                st[0], st[1] = -d, v             # turned around far enough: one swing
                self._shake_flips.append(now)
        self._shake_flips = [t for t in self._shake_flips if now - t < self.SHAKE_WINDOW]
        if len(self._shake_flips) >= self.SHAKE_SWINGS and not self.shaken:
            self.shaken = True
            self.shaking.emit()
