"""Token statistics from local Claude Code transcripts (read-only).

Counted like the Codex pet: input + cache_creation + cache_read + output for
every assistant API message, de-duplicated by message id.  Streaming writes one
transcript line per content block with the same message id, so each field
keeps its maximum.  Only counts and timestamps are cached - no content.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, Signal

from .activity import parse_ts
from .config import PROJECTS_DIR, TOKENS_DB


class TokenStats(QObject):
    updated = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._busy = False
        self._again = False
        self.snapshot: dict = {}

    # called from the GUI thread; work happens on a short-lived thread
    def refresh(self) -> None:
        with self._lock:
            if self._busy:
                self._again = True
                return
            self._busy = True
        threading.Thread(target=self._run, name="token-scan", daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                snap = self._scan_and_aggregate()
                self.snapshot = snap
                self.updated.emit(snap)
            except Exception as e:  # keep the pet alive whatever the disk does
                self.updated.emit({"error": str(e)})
            with self._lock:
                if not self._again:
                    self._busy = False
                    return
                self._again = False

    # ---- scanning ----------------------------------------------------------
    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(TOKENS_DB, timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS msgs(id TEXT PRIMARY KEY, ts REAL, inp INT, cc INT, cr INT, out INT, model TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, offset INT)")
        db.execute("CREATE INDEX IF NOT EXISTS msgs_ts ON msgs(ts)")
        return db

    def _scan_and_aggregate(self) -> dict:
        db = self._db()
        try:
            offsets = dict(db.execute("SELECT path, offset FROM files"))
            files = list(PROJECTS_DIR.glob("*/*.jsonl")) + list(PROJECTS_DIR.glob("*/*/subagents/*.jsonl"))
            for p in files:
                key = str(p)
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                off = offsets.get(key, 0)
                if size < off:
                    off = 0
                if size == off:
                    continue
                rows, new_off = self._read_usage(p, off)
                if rows:
                    db.executemany(
                        "INSERT INTO msgs(id, ts, inp, cc, cr, out, model) VALUES(?,?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET inp=max(inp, excluded.inp), cc=max(cc, excluded.cc), "
                        "cr=max(cr, excluded.cr), out=max(out, excluded.out), ts=min(ts, excluded.ts)", rows)
                db.execute("INSERT OR REPLACE INTO files(path, offset) VALUES(?, ?)", (key, new_off))
            db.commit()
            return self._aggregate(db)
        finally:
            db.close()

    @staticmethod
    def _read_usage(p, off: int):
        rows = []
        with open(p, "rb") as fh:
            fh.seek(off)
            data = fh.read()
        end = data.rfind(b"\n")
        if end < 0:
            return rows, off
        for raw in data[:end].split(b"\n"):
            if b'"usage"' not in raw or b'"assistant"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if d.get("type") != "assistant":
                continue
            m = d.get("message") or {}
            u = m.get("usage") or {}
            if not u or m.get("model") == "<synthetic>":
                continue
            mid = m.get("id") or d.get("requestId") or d.get("uuid")
            if not mid:
                continue
            rows.append((mid, parse_ts(d.get("timestamp")),
                         int(u.get("input_tokens") or 0), int(u.get("cache_creation_input_tokens") or 0),
                         int(u.get("cache_read_input_tokens") or 0), int(u.get("output_tokens") or 0),
                         m.get("model") or ""))
        return rows, off + end + 1

    # ---- aggregation ---------------------------------------------------------
    @staticmethod
    def _aggregate(db: sqlite3.Connection) -> dict:
        now = datetime.now()
        today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start30 = today0 - timedelta(days=29)
        hour_now = now.replace(minute=0, second=0, microsecond=0)
        start24 = hour_now - timedelta(hours=23)
        days30 = [0] * 30
        hours24 = [0] * 24
        today_parts = [0, 0, 0, 0]
        for ts, inp, cc, cr, out in db.execute(
                "SELECT ts, inp, cc, cr, out FROM msgs WHERE ts >= ?", (start30.timestamp(),)):
            total = inp + cc + cr + out
            dt = datetime.fromtimestamp(ts)
            di = (dt.date() - start30.date()).days
            if 0 <= di < 30:
                days30[di] += total
            if dt >= start24:
                hi = int((dt - start24).total_seconds() // 3600)
                if 0 <= hi < 24:
                    hours24[hi] += total
            if dt >= today0:
                today_parts[0] += inp
                today_parts[1] += cc
                today_parts[2] += cr
                today_parts[3] += out
        all_total = db.execute("SELECT COALESCE(SUM(inp+cc+cr+out),0) FROM msgs").fetchone()[0]
        return {
            "time": time.time(),
            "today": sum(today_parts),
            "today_parts": today_parts,              # input, cache write, cache read, output
            "h24": sum(hours24),
            "d7": sum(days30[-7:]),
            "d30": sum(days30),
            "all": all_total,
            "hours24": hours24,
            "hours24_start": start24.timestamp(),
            "days30": days30,
            "days30_start": start30.timestamp(),
        }


def fmt_tokens(n: float) -> str:
    n = float(n)
    if n >= 1e9:
        return f"{n / 1e9:.2f}B"
    if n >= 1e6:
        return f"{n / 1e6:.2f}M"
    if n >= 1e4:
        return f"{n / 1e3:.1f}K"
    return f"{int(n):,}"
