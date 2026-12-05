"""Entry point: wires windows, data sources and the tray together."""
from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import subprocess
import sys
import time
import traceback
from ctypes import wintypes

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import __version__
from .activity import ActivityWatcher
from .claudeproc import PET_MUTEX, WATCHER_MUTEX, claude_desktop_running, hold_mutex, mutex_exists, wait_pid_exit
from .config import ICON_PATH, LOG_PATH, RESTART_FLAG, ROOT, Palette as P, Settings
from .director import Director
from .pet_window import PetWindow
from .player import FrameStore, Player
from .quota import QuotaClient
from .tokens import TokenStats
from .ui import InfoCard, SpeechBubble

INSTANCE_KEY = "ClaudePet-single-instance"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "ClaudePet"

MENU_QSS = f"""
QMenu {{ background: {P.paper}; border: 1px solid {P.paper_edge}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ color: {P.ink}; padding: 6px 22px 6px 14px; border-radius: 6px; font-size: 13px; }}
QMenu::item:selected {{ background: {P.track}; }}
QMenu::item:disabled {{ color: {P.ink_faint}; }}
QMenu::separator {{ height: 1px; background: {P.paper_edge}; margin: 5px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 4px; }}
"""


# ---- Windows helpers ------------------------------------------------------------
class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


def foreground_is_fullscreen(own_pids: set[int]) -> bool:
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(hwnd, cls, 64)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                         "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow"):
            return False
        if u.IsZoomed(hwnd):          # a maximized window is not a fullscreen video/game
            return False
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in own_pids:
            return False
        r = _RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(r)):
            return False
        mon = u.MonitorFromWindow(hwnd, 2)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
    except Exception:
        return False


def _pythonw() -> str:
    pyw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return str(pyw) if pyw.exists() else sys.executable.replace("python.exe", "pythonw.exe")


def autostart_command() -> str:
    # at sign-in only the tiny watcher starts; it launches the pet when Claude desktop opens
    return f'"{_pythonw()}" "{ROOT / "ClaudePetWatcher.pyw"}"'


def autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0] == autostart_command()
    except OSError:
        return False


def start_watcher() -> None:
    import subprocess
    if mutex_exists(WATCHER_MUTEX):
        return
    subprocess.Popen([_pythonw(), str(ROOT / "ClaudePetWatcher.pyw")], cwd=str(ROOT),
                     creationflags=0x00000008 | 0x00000200, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def set_autostart(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


# ---- application ----------------------------------------------------------------
class PetApp:
    def __init__(self, app: QApplication):
        self.app = app
        self.s = Settings.load()
        screen = QGuiApplication.primaryScreen()
        if self.s.pos:
            screen = QGuiApplication.screenAt(QPoint(*self.s.pos)) or screen
        self.store = FrameStore(self.s.scale, screen.devicePixelRatio())
        self.player = Player(self.store)
        self.pet = PetWindow(self.player, self.s.always_on_top)
        self.bubble = SpeechBubble()
        self.card = InfoCard(self.s)
        self.activity = ActivityWatcher()
        self.quota = QuotaClient(self.s)
        self.tokens = TokenStats()
        self.director = Director(self.s, self.player, self.pet, self.bubble, self.card,
                                 self.activity, self.quota, self.tokens)

        self.card.context_menu.connect(self.show_menu)
        self.pet.context_menu.connect(self.show_menu)
        self.card.refresh_requested.connect(self.refresh_all)
        self.card.range_changed.connect(self._save_range)
        self.tokens.updated.connect(self.card.set_tokens)
        self.activity.usage_seen.connect(self._usage_seen)
        self.pet.moved.connect(self._check_screen)
        self.activity.state_changed.connect(lambda st, info: logging.info("state %s %s", st, info.get("detail", "")))
        self.player.clip_started.connect(lambda c, t: logging.info("clip %s (%s)", c, t))

        self._token_debounce = QTimer(singleShot=True, interval=4000, timeout=self.tokens.refresh)
        self._token_timer = QTimer(interval=30_000, timeout=self.tokens.refresh)
        self._quota_timer = QTimer(interval=5_000, timeout=self._quota_due)
        self._fs_timer = QTimer(interval=1500, timeout=self._check_fullscreen)
        self._follow_timer = QTimer(interval=3000, timeout=self._follow_claude)
        self._claude_seen = False
        self._claude_missing = 0
        self._fullscreen = False
        self._user_hidden = False
        self._last_quota_try = 0.0

        # place and show
        if self.s.pos:
            self.pet.move(*self.s.pos)
        else:
            self.pet.place_default()
        self.pet.clamp_to_screen()
        self.player.start()
        QTimer.singleShot(60, self._show_all)

        self.activity.start()
        self.tokens.refresh()
        QTimer.singleShot(1500, lambda: self.quota.refresh(force=True))
        self._token_timer.start()
        self._quota_timer.start()
        self._fs_timer.start()
        self._follow_timer.start()
        self.activity.event.connect(self._on_activity_event)
        self._build_tray()
        if self.s.follow_claude:
            QTimer.singleShot(2000, lambda: self._set_follow(True))

    # ---- visibility ---------------------------------------------------------------
    def _show_all(self) -> None:
        if self._user_hidden or self._fullscreen:
            return
        self.pet.show()
        if self.s.show_capsule:
            self.card.show()
        self.director.reanchor()
        self.player.pause(False)
        self.director.set_hidden(False)

    def _hide_all(self) -> None:
        self.player.pause(True)
        self.director.set_hidden(True)
        self.bubble.hide()
        self.card.collapse()
        self.card.hide()
        self.pet.hide()

    def toggle_visible(self) -> None:
        self._user_hidden = not self._user_hidden
        if self._user_hidden:
            self._hide_all()
        else:
            self._show_all()
        self._sync_menu()

    def _check_fullscreen(self) -> None:
        if not self.s.hide_on_fullscreen:
            fs = False
        else:
            fs = foreground_is_fullscreen({QApplication.applicationPid()})
        if fs != self._fullscreen:
            self._fullscreen = fs
            if fs:
                self._hide_all()
            else:
                self._show_all()

    def _check_screen(self) -> None:
        scr = self.pet.screen()
        if scr is not None and abs(scr.devicePixelRatio() - self.store.dpr) > 0.01 and not self.director.dragging:
            self.player.reset_size(self.s.scale, scr.devicePixelRatio())

    # ---- data refresh ----------------------------------------------------------------
    def _usage_seen(self) -> None:
        if not self._token_debounce.isActive():
            self._token_debounce.start()

    def _on_activity_event(self, kind: str, _info: dict) -> None:
        # a finished turn changes the 5-hour number: fetch it soon after
        if kind in ("done", "interrupted"):
            QTimer.singleShot(4000, self._quota_after_turn)

    def _quota_after_turn(self) -> None:
        if self.quota.age() > 20:
            self.quota.refresh(force=True)

    def _quota_due(self) -> None:
        q = self.quota.data
        age = self.quota.age()
        # While Claude works the 5-hour window moves ~1%/min.  Keep one CLI alive and poll it
        # often (it answers from a ~1 min cache, then refetches); let it go when things are quiet.
        busy = self.activity.active() or self.activity.recent(300) or self.card.is_expanded()
        self.quota.set_keep_alive(busy)
        if busy:
            due = 15
        elif self.activity.recent(900):
            due = 120
        else:
            due = 600
        if q.get("status") in ("error", "loading"):
            due = 120
        if q.get("status") in ("login", "no_cli"):
            due = 60                      # the user may log in any moment
        if q.get("status") == "unavailable":
            due = 600
        resets = [w.get("resets_at") for w in (q.get("five_hour"), q.get("seven_day")) if w]
        if any(r and time.time() > r + 5 and q.get("fetched", 0) < r for r in resets):
            due = 0
        if age >= due:
            self.quota.refresh()
        self.card.update()

    def refresh_all(self) -> None:
        self.quota.refresh(force=True)
        self.tokens.refresh()

    def _save_range(self, r: str) -> None:
        self.s.token_range = r
        self.s.save()

    # ---- menu / tray ------------------------------------------------------------------
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(QIcon(str(ICON_PATH)), self.app)
        self.tray.setToolTip("Claude 桌宠")
        self.menu = QMenu()
        self.menu.setStyleSheet(MENU_QSS)
        m = self.menu
        self.a_show = m.addAction("隐藏桌宠", self.toggle_visible)
        m.addAction("额度与 Token", self._open_panel)
        m.addSeparator()
        size_menu = m.addMenu("大小")
        size_menu.setStyleSheet(MENU_QSS)
        grp = QActionGroup(size_menu)
        self.size_actions = {}
        for key, label in (("small", "小"), ("medium", "中"), ("large", "大")):
            a = size_menu.addAction(label, lambda k=key: self.set_size(k))
            a.setCheckable(True)
            grp.addAction(a)
            self.size_actions[key] = a
        self.a_top = self._check(m, "始终置顶", "always_on_top", self._apply_on_top)
        self.a_capsule = self._check(m, "显示信息卡片", "show_capsule", self._apply_capsule)
        m.addSeparator()
        self.a_status = self._check(m, "跟随 Claude Code 工作状态", "status_link")
        self.a_idle = self._check(m, "闲置时随机动作", "idle_actions")
        self.a_lines = self._check(m, "偶尔说句话", "random_lines")
        self.a_fs = self._check(m, "全屏时自动让位", "hide_on_fullscreen")
        m.addSeparator()
        self.a_auto = QAction("跟随 Claude 桌面端启动和退出", m, checkable=True)
        self.a_auto.toggled.connect(self._set_follow)
        m.addAction(self.a_auto)
        about = m.addAction(f"ClaudePet {__version__}")
        about.setEnabled(False)
        m.addAction("重启桌宠", self.restart)
        m.addAction("退出", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._sync_menu()

    def _check(self, menu: QMenu, label: str, attr: str, apply=None) -> QAction:
        a = QAction(label, menu, checkable=True)
        a.setChecked(bool(getattr(self.s, attr)))

        def on(v, attr=attr, apply=apply):
            setattr(self.s, attr, bool(v))
            self.s.save()
            if apply:
                apply()
        a.toggled.connect(on)
        menu.addAction(a)
        return a

    def _sync_menu(self) -> None:
        self.a_show.setText("显示桌宠" if self._user_hidden else "隐藏桌宠")
        for k, a in self.size_actions.items():
            a.setChecked(k == self.s.size)
        self.a_auto.blockSignals(True)
        self.a_auto.setChecked(self.s.follow_claude)
        self.a_auto.blockSignals(False)

    def show_menu(self, pos: QPoint) -> None:
        self._sync_menu()
        self.menu.popup(pos)

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self._user_hidden:
                self.toggle_visible()
            else:
                self._open_panel()

    def _open_panel(self) -> None:
        if self._user_hidden:
            self.toggle_visible()
        if not self.s.show_capsule:
            self.a_capsule.setChecked(True)
        if not self.card.is_expanded():
            self.director.on_card_toggle()

    def _set_follow(self, on: bool) -> None:
        """Follow mode = watcher registered at sign-in + pet quits when Claude desktop closes."""
        self.s.follow_claude = bool(on)
        self.s.save()
        try:
            if on and not autostart_enabled():
                set_autostart(True)
            elif not on:
                set_autostart(False)
            if on:
                start_watcher()
        except OSError as e:
            logging.warning("follow mode: %s", e)
        self._sync_menu()

    def _follow_claude(self) -> None:
        if RESTART_FLAG.exists():                  # restart asked for from outside (e.g. after an update)
            try:
                RESTART_FLAG.unlink()
            except OSError:
                pass
            else:
                self.restart()
                return
        if not self.s.follow_claude:
            return
        if claude_desktop_running():
            self._claude_seen = True
            self._claude_missing = 0
        elif self._claude_seen:
            self._claude_missing += 1
            if self._claude_missing >= 2:          # gone for ~6 s: Claude was closed
                logging.info("Claude desktop closed - quitting")
                self.quit()

    def _apply_on_top(self) -> None:
        self.pet.set_on_top(self.s.always_on_top)

    def _apply_capsule(self) -> None:
        if self.s.show_capsule and self.pet.isVisible():
            self.card.show()
            self.director.reanchor()
        else:
            self.card.collapse()
            self.card.hide()

    def set_size(self, key: str) -> None:
        if key == self.s.size:
            return
        old = self.pet.frameGeometry()
        self.s.size = key
        scr = self.pet.screen() or QGuiApplication.primaryScreen()
        self.player.reset_size(self.s.scale, scr.devicePixelRatio())
        self.pet.resync_size()
        # keep the feet where they were
        self.pet.move(old.center().x() - self.pet.width() // 2, old.bottom() - self.pet.height() + 1)
        self.pet.clamp_to_screen()
        self.s.pos = [self.pet.x(), self.pet.y()]
        self.s.save()
        self.director.reanchor()
        self._sync_menu()

    def restart(self) -> None:
        """Start a fresh pet that waits for this one to exit, then quit."""
        logging.info("restarting")
        subprocess.Popen([_pythonw(), str(ROOT / "ClaudePet.pyw"), "--after", str(os.getpid())], cwd=str(ROOT),
                         creationflags=0x00000008 | 0x00000200, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.quit()

    def quit(self) -> None:
        self.s.pos = [self.pet.x(), self.pet.y()]
        self.s.save()
        self.tray.hide()
        self.quota._stop()
        self.app.quit()


def main() -> int:
    handler = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[handler])
    if "--after" in sys.argv:                  # restarted: let the old instance finish exiting first
        try:
            wait_pid_exit(int(sys.argv[sys.argv.index("--after") + 1]))
        except (IndexError, ValueError):
            pass

    def hook(t, v, tb):
        logging.error("".join(traceback.format_exception(t, v, tb)))
        sys.__excepthook__(t, v, tb)
    sys.excepthook = hook

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("ClaudePet")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(ICON_PATH)))

    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    _pet_mutex = hold_mutex(PET_MUTEX)  # noqa: F841  kept alive so the watcher sees the pet is running
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)

    pet = PetApp(app)

    def on_conn():
        c = server.nextPendingConnection()
        if c is not None:
            c.readyRead.connect(lambda: (pet._user_hidden and pet.toggle_visible()))
    server.newConnection.connect(on_conn)
    logging.info("ClaudePet %s started", __version__)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
