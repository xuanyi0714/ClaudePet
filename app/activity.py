"""Follow Claude Code sessions of the Claude desktop app (Code tab) read-only.

Desktop Code-tab sessions write their transcripts to ~/.claude/projects/**.jsonl
with `"entrypoint": "claude-desktop"`.  We only tail those files - nothing is
written, no hooks or settings are touched.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .config import PROJECTS_DIR

ENTRYPOINT = "claude-desktop"
STALE_SEC = 150          # recent-activity window used for "recently active" checks
TURN_MAX = 12 * 60       # a turn with no transcript writes for this long is treated as over (app closed/crashed)
GEN_AFTER_SEC = 6        # silence after a tool result = Claude is thinking / generating the next step
TOOL_KINDS = {"read", "web", "edit", "run", "agent"}
ASK_AFTER_SEC = 7        # an edit tool still pending this long is probably waiting for approval
TAIL_BYTES = 256 * 1024

READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "ToolSearch", "Skill", "ListMcpResourcesTool",
              "ReadMcpResourceTool"}
WEB_TOOLS = {"WebFetch", "WebSearch"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
RUN_TOOLS = {"Bash", "PowerShell", "BashOutput", "KillShell", "KillBash", "Monitor", "TaskStop", "TaskOutput"}
AGENT_TOOLS = {"Agent", "Task", "SendMessage"}
ASK_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
QUIET_TOOLS = {"mcp__ccd_turn__update_plan", "TodoWrite", "mcp__ccd_session__mark_chapter"}


def tool_kind(name: str) -> str | None:
    if name in QUIET_TOOLS:
        return None
    if name in READ_TOOLS:
        return "read"
    if name in WEB_TOOLS or "browser" in name.lower() or "chrome" in name.lower():
        return "web"
    if name in EDIT_TOOLS:
        return "edit"
    if name in RUN_TOOLS:
        return "run"
    if name in AGENT_TOOLS:
        return "agent"
    if name in ASK_TOOLS:
        return "ask"
    return "run"


def tool_detail(name: str, inp: dict) -> str:
    try:
        if name in EDIT_TOOLS or name in ("Read", "NotebookRead"):
            p = inp.get("file_path") or inp.get("notebook_path") or ""
            return Path(p).name
        if name in ("Grep", "Glob"):
            return str(inp.get("pattern", ""))[:28]
        if name in RUN_TOOLS:
            d = inp.get("description") or inp.get("command") or ""
            return str(d).splitlines()[0][:30] if d else ""
        if name in AGENT_TOOLS:
            return str(inp.get("description", ""))[:28]
        if name == "WebFetch":
            from urllib.parse import urlparse
            return urlparse(inp.get("url", "")).netloc
        if name == "WebSearch":
            return str(inp.get("query", ""))[:28]
    except Exception:
        pass
    return ""


def parse_ts(s: str | None) -> float:
    if not s:
        return time.time()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


@dataclass
class Session:
    sid: str
    cwd: str = ""
    state: str = "idle"
    detail: str = ""
    tool: str = ""
    updated: float = 0.0
    turn_start: float = 0.0
    pending: dict = field(default_factory=dict)     # tool_use_id -> (name, ts)
    last_input_ts: float = 0.0                      # timestamp of the entry that triggered the current request
    msg_out: dict = field(default_factory=dict)     # message id -> (first_ts, last_ts, output_tokens, start_ts)
    done_mid: str = ""
    last_entry: float = 0.0                         # timestamp of the newest transcript entry                              # message that ended the turn (its later block lines are echoes)


@dataclass
class _File:
    path: Path
    offset: int
    buf: bytes = b""


class ActivityWatcher(QObject):
    # kind: prompt / thinking / writing / read / web / edit / run / agent / ask / compact / error / retry / done / interrupted
    event = Signal(str, dict)
    state_changed = Signal(str, dict)   # aggregate state of the most recent session
    speed = Signal(float)               # output tokens/s of the latest finished response (approximate)
    usage_seen = Signal()               # a new assistant usage block appeared (token stats can refresh)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files: dict[Path, _File] = {}
        self.sessions: dict[str, Session] = {}
        self.current: Session | None = None
        self._replaying = False
        self._last_scan = 0.0
        self._last_state = ("", "")
        self._timer = QTimer(self, interval=600, timeout=self.poll)

    def start(self) -> None:
        self._discover(initial=True)
        self._emit_state()
        self._timer.start()

    # ---- files ----------------------------------------------------------
    def _candidates(self):
        if not PROJECTS_DIR.is_dir():
            return
        for proj in PROJECTS_DIR.iterdir():
            if not proj.is_dir():
                continue
            yield from proj.glob("*.jsonl")

    def _discover(self, initial: bool = False) -> None:
        now = time.time()
        self._last_scan = now
        for p in self._candidates():
            if p in self.files:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if initial:
                if now - st.st_mtime < STALE_SEC * 2:
                    f = _File(p, max(0, st.st_size - TAIL_BYTES))
                    self.files[p] = f
                    self._replaying = True
                    self._read(f, skip_partial_first=f.offset > 0)
                    self._replaying = False
                else:
                    self.files[p] = _File(p, st.st_size)
            else:
                # a file we have never seen: a new session -> read from the start
                self.files[p] = _File(p, 0)

    def poll(self) -> None:
        if time.time() - self._last_scan > 4:
            self._discover()
        for f in list(self.files.values()):
            try:
                size = f.path.stat().st_size
            except OSError:
                self.files.pop(f.path, None)
                continue
            if size < f.offset:                  # rewritten
                f.offset, f.buf = 0, b""
            if size > f.offset:
                self._read(f)
        self._check_timeouts()
        self._emit_state()

    def _read(self, f: _File, skip_partial_first: bool = False) -> None:
        try:
            with open(f.path, "rb") as fh:
                fh.seek(f.offset)
                data = fh.read(8 * 1024 * 1024)
        except OSError:
            return
        f.offset += len(data)
        data = f.buf + data
        lines = data.split(b"\n")
        f.buf = lines.pop()                      # trailing partial line
        if skip_partial_first and lines:
            lines = lines[1:]
        for raw in lines:
            if b'"entrypoint":"' + ENTRYPOINT.encode() + b'"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            self._handle(d)

    # ---- transcript semantics ------------------------------------------
    def _session(self, d: dict) -> Session:
        sid = d.get("sessionId", "?")
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = Session(sid)
        if d.get("cwd"):
            s.cwd = d["cwd"]
        return s

    def _set(self, s: Session, state: str, ts: float, detail: str = "", tool: str = "", emit: dict | None = None) -> None:
        s.state, s.detail, s.tool, s.updated = state, detail, tool, ts
        if self.current is None or self.current is s or ts >= self.current.updated:
            self.current = s
        if emit is not None and not self._replaying:
            info = {"session": s.sid, "cwd": s.cwd, "detail": detail, "tool": tool}
            info.update(emit)
            self.event.emit(state, info)

    def _handle(self, d: dict) -> None:
        t = d.get("type")
        ts = parse_ts(d.get("timestamp"))
        if d.get("isSidechain"):
            # sub-agent work keeps the main session alive but does not drive the pet
            s = self._session(d)
            s.updated = max(s.updated, ts)
            s.last_entry = max(s.last_entry, ts)
            return
        s = self._session(d)
        s.last_entry = max(s.last_entry, ts)
        if t == "user":
            self._on_user(s, d, ts)
        elif t == "assistant":
            self._on_assistant(s, d, ts)
        elif t == "system":
            sub = d.get("subtype")
            if sub == "compact_boundary":
                self._set(s, "compact", ts, emit={})
            elif sub == "api_error":
                self._set(s, "retry", ts, emit={})
            elif sub == "stop_hook_summary" and s.state == "done":
                s.updated = ts

    def _on_user(self, s: Session, d: dict, ts: float) -> None:
        msg = d.get("message") or {}
        content = msg.get("content")
        origin = (d.get("origin") or {}).get("kind")
        s.last_input_ts = ts
        if isinstance(content, list) and any(c.get("type") == "tool_result" for c in content if isinstance(c, dict)):
            err = False
            for c in content:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    s.pending.pop(c.get("tool_use_id"), None)
                    if c.get("is_error"):
                        txt = json.dumps(c.get("content"), ensure_ascii=False)[:400].lower()
                        # a declined permission is not an error of Claude's
                        if "doesn't want to proceed" not in txt and "rejected" not in txt and "denied" not in txt:
                            err = True
            if err:
                self._set(s, "error", ts, emit={})
            elif s.state == "ask":
                self._set(s, "thinking", ts)
            return
        text = content if isinstance(content, str) else " ".join(
            c.get("text", "") for c in (content or []) if isinstance(c, dict) and c.get("type") == "text")
        if "[Request interrupted by user" in text:
            s.pending.clear()
            self._set(s, "interrupted", ts, emit={})
            return
        if origin == "human" and not d.get("isMeta"):
            s.pending.clear()
            s.turn_start = ts
            self._set(s, "prompt", ts, emit={"text": text[:80]})

    def _on_assistant(self, s: Session, d: dict, ts: float) -> None:
        msg = d.get("message") or {}
        if msg.get("model") == "<synthetic>":
            return
        mid = msg.get("id") or d.get("uuid")
        usage = msg.get("usage") or {}
        if mid:
            first, _, _, start = s.msg_out.get(mid, (ts, ts, 0, s.last_input_ts or ts))
            s.msg_out[mid] = (first, ts, max(int(usage.get("output_tokens") or 0), s.msg_out.get(mid, (0, 0, 0, 0))[2]), start)
            if len(s.msg_out) > 64:
                for k in list(s.msg_out)[:-32]:
                    del s.msg_out[k]
        if usage and not self._replaying:
            self.usage_seen.emit()
        if mid and mid == s.done_mid:
            return
        for c in msg.get("content") or []:
            if not isinstance(c, dict):
                continue
            ct = c.get("type")
            if ct == "thinking" or ct == "redacted_thinking":
                if s.state not in ("thinking",):
                    self._set(s, "thinking", ts, emit={})
                else:
                    s.updated = ts
            elif ct == "text":
                if (c.get("text") or "").strip():
                    if s.state != "writing":
                        self._set(s, "writing", ts, emit={})
                    else:
                        s.updated = ts
            elif ct == "tool_use":
                name = c.get("name", "")
                kind = tool_kind(name)
                detail = tool_detail(name, c.get("input") or {})
                s.pending[c.get("id")] = (name, ts, detail)
                if kind is None:
                    s.updated = ts
                    continue
                self._set(s, kind, ts, detail=detail, tool=name, emit={})
        if msg.get("stop_reason") == "end_turn":
            s.pending.clear()
            s.done_mid = mid or ""
            self._report_speed(s, mid)
            self._set(s, "done", ts, emit={"duration": ts - (s.turn_start or ts)})
        elif msg.get("stop_reason") == "tool_use":
            self._report_speed(s, mid)

    def _report_speed(self, s: Session, mid: str | None) -> None:
        if self._replaying or not mid or mid not in s.msg_out:
            return
        first, last, out, start = s.msg_out[mid]
        dt = last - start
        if out >= 40 and dt > 0.8:
            self.speed.emit(out / dt)

    def _check_timeouts(self) -> None:
        now = time.time()
        for s in self.sessions.values():
            if s.state in ("idle", "done", "interrupted"):
                continue
            for name, t0, detail in list(s.pending.values()):
                if name in EDIT_TOOLS and now - t0 > ASK_AFTER_SEC and s.state != "ask":
                    self._set(s, "ask", now, detail=detail, tool=name, emit={"guess": True})
                    break
            silent = now - max(s.last_entry, s.updated)
            if silent > TURN_MAX:
                s.state = "idle"
                s.pending.clear()
                continue
            # Nothing new is written while the model thinks or streams a long answer / file.
            # Once the last tool has returned (or the prompt was received), that silence is work.
            if not s.pending and silent > GEN_AFTER_SEC and (
                    s.state in TOOL_KINDS or s.state in ("prompt", "writing", "error", "compact", "retry")):
                self._set(s, "thinking", now, emit={})

    # ---- aggregate -------------------------------------------------------
    def active(self) -> bool:
        s = self.current
        return bool(s and s.state not in ("idle", "done", "interrupted")
                    and time.time() - max(s.last_entry, s.updated) < TURN_MAX)

    def recent(self, sec: float = 90) -> bool:
        s = self.current
        return bool(s and time.time() - max(s.updated, s.last_entry) < sec)

    def _emit_state(self) -> None:
        s = self.current
        if s is None:
            state, info = "idle", {}
        else:
            state = s.state
            if state in ("done", "interrupted") and time.time() - s.updated > 90:
                state = "idle"
            info = {"session": s.sid, "cwd": s.cwd, "detail": s.detail, "tool": s.tool, "since": s.updated,
                    "turn_start": s.turn_start}
        key = (state, info.get("detail", ""))
        if key != self._last_state:
            self._last_state = key
            self.state_changed.emit(state, info)
