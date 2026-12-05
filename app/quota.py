"""Plan quota (5-hour / weekly) via the official Claude Code SDK control request.

We start the standalone CLI in stream-json mode and send only a
`get_usage` control request - no prompt, no model call, no transcript.  The
CLI uses its own login (`claude auth login`); the pet never reads credentials.
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

TIMEOUT_MS = 45_000


def find_cli(override: str = "") -> str | None:
    cands = []
    if override:
        cands.append(override)
    w = shutil.which("claude")
    if w:
        cands.append(w)
    cands.append(str(Path.home() / ".local" / "bin" / "claude.exe"))
    for c in cands:
        if not c or not Path(c).is_file():
            continue
        low = c.lower()
        if "claude-data" in low or "anthropicclaude" in low:   # the desktop app's private copy
            continue
        return c
    return None


def _parse_reset(v) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v) / (1000.0 if v > 1e12 else 1.0)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _window(w) -> dict | None:
    if not isinstance(w, dict):
        return None
    u = w.get("utilization_precise", w.get("utilization", w.get("used_percentage")))
    if u is None:
        return None
    u = float(u)        # percent used, 0..100
    return {"used": max(0.0, min(100.0, u)), "resets_at": _parse_reset(w.get("resets_at"))}


class QuotaClient(QObject):
    """status: loading | ok | login | unavailable | no_cli | error"""
    updated = Signal(dict)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.proc: QProcess | None = None     # kept alive while Claude is busy (keep_alive=True)
        self.buf = b""
        self.data: dict = {"status": "loading"}
        self.keep_alive = False
        self._waiting: str | None = None      # request id in flight
        self._seq = 0
        self._timeout = QTimer(self, singleShot=True, timeout=self._on_timeout)
        self._last_try = 0.0

    def age(self) -> float:
        return time.time() - self.data.get("fetched", 0)

    def refresh(self, force: bool = False) -> None:
        """Ask for the usage.  A running CLI answers from its ~1-minute cache and refetches
        when that expires, so polling it often keeps the numbers within about a minute."""
        if self._waiting is not None:
            return
        if not force and time.time() - self._last_try < 10:
            return
        self._last_try = time.time()
        if self.proc is not None and self.proc.state() == QProcess.ProcessState.Running:
            self._send()
            return
        if self.proc is not None:              # still starting
            return
        cli = find_cli(self.settings.claude_cli)
        if not cli:
            self._publish({"status": "no_cli"})
            return
        p = QProcess(self)
        p.setProgram(cli)
        p.setArguments(["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                        "--no-session-persistence", "--strict-mcp-config"])
        p.setWorkingDirectory(str(Path.home()))
        p.readyReadStandardOutput.connect(self._on_out)
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(self._on_error)
        p.started.connect(self._send)
        self.proc = p
        self.buf = b""
        self._waiting = "starting"
        self._timeout.start(TIMEOUT_MS)
        p.start()

    def set_keep_alive(self, on: bool) -> None:
        """Busy: keep one CLI running for cheap frequent polls.  Idle: let it go (it costs ~200 MB)."""
        self.keep_alive = on
        if not on and self._waiting is None:
            self._stop()

    def _send(self) -> None:
        if self.proc is None:
            return
        self._seq += 1
        rid = f"pet-usage-{self._seq}"
        self._waiting = rid
        req = {"type": "control_request", "request_id": rid,
               "request": {"subtype": "get_usage", "skip_behaviors": True}}
        self.proc.write((json.dumps(req) + "\n").encode())
        self._timeout.start(30_000)

    def _on_out(self) -> None:
        if self.proc is None:
            return
        self.buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") != "control_response":
                continue
            r = o.get("response") or {}
            if r.get("request_id") not in (None, self._waiting):
                continue
            self._waiting = None
            self._timeout.stop()
            if r.get("subtype") != "success":
                self._publish({"status": "error", "error": str(r.get("error", ""))[:200]})
            else:
                d = self._parse(r.get("response") or r)
                old = (self.data.get("five_hour") or {}).get("used")
                new = (d.get("five_hour") or {}).get("used")
                if new != old or d.get("status") != self.data.get("status"):
                    logging.info("quota %s 5h=%s week=%s", d.get("status"), new,
                                 (d.get("seven_day") or {}).get("used"))
                self._publish(d)
            if not self.keep_alive:
                self._stop()
            return

    def _parse(self, resp: dict) -> dict:
        rl = resp.get("rate_limits")
        out = {"status": "ok", "plan": resp.get("subscription_type"), "fetched": time.time()}
        if not resp.get("rate_limits_available") or not isinstance(rl, dict):
            out["status"] = "login" if not resp.get("subscription_type") else "unavailable"
            return out
        out["five_hour"] = _window(rl.get("five_hour"))
        out["seven_day"] = _window(rl.get("seven_day"))
        extra = []
        for key, label in (("seven_day_opus", "Opus 周额度"), ("seven_day_sonnet", "Sonnet 周额度")):
            w = _window(rl.get(key))
            if w:
                extra.append(dict(w, label=label))
        for m in rl.get("model_scoped") or []:
            w = _window(m)
            if w:
                extra.append(dict(w, label=f"{m.get('display_name', '模型')} 周额度"))
        out["extra"] = extra
        return out

    def _publish(self, d: dict) -> None:
        if d.get("status") != "ok" and self.data.get("status") == "ok" and d.get("status") == "error":
            # keep the last good numbers, mark them as stale
            self.data = dict(self.data, stale=True)
        else:
            self.data = d
        self.updated.emit(self.data)

    def _on_timeout(self) -> None:
        self._publish({"status": "error", "error": "timeout"})
        self._stop()                           # a stuck CLI is restarted on the next poll

    def _on_error(self, _err) -> None:
        if self.proc is not None and self.proc.state() == QProcess.ProcessState.NotRunning:
            self._publish({"status": "error", "error": self.proc.errorString()})
            self._stop()

    def _on_finished(self, *_a) -> None:
        if self.proc is not None:
            self._on_out()
        if self.proc is not None:            # exited without answering
            self._publish({"status": "error", "error": "cli exited"})
            self._stop()

    def _stop(self) -> None:
        self._timeout.stop()
        self._waiting = None
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.readyReadStandardOutput.disconnect()
            p.finished.disconnect()
            p.errorOccurred.disconnect()
        except (RuntimeError, TypeError):
            pass
        if p.state() != QProcess.ProcessState.NotRunning:
            # never block the UI: close stdin, give the CLI a moment to exit, then make sure
            p.closeWriteChannel()
            p.finished.connect(p.deleteLater)
            def ensure_dead(p=p):
                try:
                    if p.state() != QProcess.ProcessState.NotRunning:
                        p.kill()
                except RuntimeError:      # already finished and deleted
                    pass
            QTimer.singleShot(3000, ensure_dead)
        else:
            p.deleteLater()


def remaining(w: dict | None) -> float | None:
    """Remaining percent of a window, or None when unknown / already reset."""
    if not w:
        return None
    r = w.get("resets_at")
    if r and r < time.time():
        return None          # window rolled over; wait for fresh data rather than guess
    return max(0.0, 100.0 - w["used"])


def fmt_reset(ts: float | None) -> str:
    if not ts:
        return ""
    sec = ts - time.time()
    if sec <= 0:
        return "已重置，等待刷新"
    m = int(sec // 60)
    if m < 60:
        return f"{max(m, 1)} 分钟后重置"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} 小时 {m} 分后重置"
    d, h = divmod(h, 24)
    when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
    return f"{d} 天 {h} 小时后重置（{when}）"
