"""Decides what the pet does.

Restraint rules (after the Codex pet):
* an action always plays to its end; clicks during an action only get a short reply bubble;
* automatic actions start only from idle, at a pose-matched idle frame;
* work-status actions play in once, loop their busy middle while Claude keeps working, then end naturally;
* completion is celebrated at the next safe moment, never cutting an action;
* drag is the only thing that interrupts (physics wins).
"""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime

from PySide6.QtCore import QEasingCurve, QObject, QPoint, QTimer, QVariantAnimation

from .lines import ACTION_LINES, BUSY_POKES, RANDOM_LINES, SHAKE_LINES
from .player import IDLE
from .quota import remaining

STATUS_ACTION = {
    "prompt": "receive_letter",
    "thinking": "work_think_sway",
    "read": "work_page_flip",
    "web": "work_page_flip",
    "edit": "work_quill_write",
    "run": "work_typewriter",
    "agent": "paper_helpers",
    "ask": "question_sign",
    "compact": "compress_booklet",
    "error": "spilled_ink",
    "done": "book_bloom",
}
# Busy middle stretch of each work clip: played in once, looped while the state lasts, then the
# clip's own ending (like 白龙 typing / Gemini's cube).  Picked where the motion is biggest and
# the two ends match best; the wrap gets a short dissolve.
WORK_LOOPS = {
    "work_typewriter": (71, 128),
    "work_think_sway": (77, 118),
    "work_page_flip": (61, 112),
    "work_quill_write": (60, 126),
    "thinking_stars": (71, 115),
    "page_stream": (48, 89),
    "cut_and_paste": (48, 84),
    "crank_gears": (49, 96),
    "paper_helpers": (75, 119),
}
WORK_SWITCH_STABLE = 2.0      # a new work kind must hold this long before we leave the loop
WORK_MIN_SHOW = 8.0           # and the current one shows at least this long
WORK_KINDS = {"thinking", "read", "web", "edit", "run", "agent"}
IDLE_VARIANTS = ["book_roof", "flower_pinwheel", "bookmark_fishing", "blow_dust", "book_stack", "paper_crane"]
INTERACTIONS = {"hide_behind_book", "skirt_twirl", "sunflower_stamp", "knock_screen", "happy_flower", "pocket_watch"}


class Director(QObject):
    def __init__(self, settings, player, pet, bubble, card, activity, quota, tokens):
        super().__init__()
        self.s = settings
        self.player, self.pet, self.bubble, self.card = player, pet, bubble, card
        card.expanded_changed.connect(self._on_card_expanded)
        self.activity, self.quota, self.tokens = activity, quota, tokens

        self.dragging = False
        self.hidden = False
        now = time.monotonic()
        self.last_action_end = now
        self.last_user = now
        self.next_idle_gap = random.uniform(40, 75)
        self.recent_idle: list[str] = []
        self.cool: dict[str, float] = {}
        self.pending_once: list[str] = []          # one-shot status actions (prompt/error/compact/ask)
        self.celebrate = False
        self.work_kind: str | None = None
        self.work_started = 0.0
        self._work_change_since: float | None = None
        self.last_status_clip = ""
        self.last_status_end = 0.0
        self.last_status_line = ""
        self.last_status_line_at = 0.0
        self.ask_since = 0.0
        self.panic_key = None
        self.pending_panic = False
        self.pending_time: str | None = None
        self.last_lamp = 0.0
        self.next_random_line = now + random.uniform(240, 480)
        self.tidied = False

        self._lift = 0.0
        self._lift_anim = QVariantAnimation(self)
        self._lift_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._lift_anim.valueChanged.connect(self._set_lift)
        player.clip_started.connect(self._on_clip_started)
        player.clip_ended.connect(self._on_clip_ended)

        pet.clicked.connect(self.on_click)
        pet.double_clicked.connect(self.on_double)
        pet.rapid_clicked.connect(self.on_rapid)
        pet.long_pressed.connect(self.on_pat)
        pet.head_hovered.connect(self.on_pat)
        pet.drag_started.connect(self.on_drag_start)
        pet.drag_ended.connect(self.on_drag_end)
        pet.shaking.connect(self.on_shaking)
        pet.moved.connect(self.reanchor)

        activity.event.connect(self.on_activity)
        activity.state_changed.connect(self.on_state)
        activity.speed.connect(self.on_speed)
        quota.updated.connect(self.on_quota)

        self._timer = QTimer(self, interval=400, timeout=self._tick)
        self._timer.start()
        self.warm_drag()
        self._check_morning()

    # ---- helpers ------------------------------------------------------------
    def cooled(self, key: str, sec: float) -> bool:
        now = time.monotonic()
        if now - self.cool.get(key, -1e9) < sec:
            return False
        self.cool[key] = now
        return True

    def say(self, text: str, ms: int = 4200) -> None:
        if not text or self.hidden or self.card.is_expanded():
            return
        self.bubble.say(text, self.bubble_anchor(), ms)

    def bubble_anchor(self) -> QPoint:
        top = self.pet.head_top_global()
        if self.card.isVisible() and self.card.side == "above":
            return self.card.bubble_anchor()
        return QPoint(top.x(), top.y() + 4)

    # while she floats (drag) her head sits higher in the 648x852 canvas: head top ~160 standing,
    # ~25 in the floating clips.  The card rises with her so it is never covered.
    FLOAT_HEAD_RISE = 135

    def _lift_to(self, target_canvas_px: float, ms: int) -> None:
        target = target_canvas_px * self.player.store.scale
        self._lift_anim.stop()
        self._lift_anim.setDuration(ms)
        self._lift_anim.setStartValue(float(self._lift))
        self._lift_anim.setEndValue(float(target))
        self._lift_anim.start()

    def _set_lift(self, v) -> None:
        self._lift = float(v)
        self.reanchor()

    def reanchor(self) -> None:
        top = self.pet.head_top_global()
        top.setY(top.y() - round(self._lift))
        self.card.place(self.pet.frameGeometry(), top)
        if self.bubble.isVisible():
            self.bubble.reanchor(self.bubble_anchor())
        if self.dragging and self.card.is_expanded():
            self.card.collapse()

    def idle_now(self) -> bool:
        return not self.dragging and self.player.is_idle()

    def play(self, clip: str, *, when: str = "now", tag: str = "", **kw) -> None:
        self.player.play(clip, when=when, tag=tag or clip, **kw)

    # ---- user interaction ------------------------------------------------------
    def _touch(self) -> None:
        self.last_user = time.monotonic()
        self.tidied = False

    def _poke_reply(self) -> None:
        if self.cooled("poke", 5):
            self.say(random.choice(BUSY_POKES), 2600)

    def on_click(self) -> None:
        self._touch()
        if self.idle_now():
            self.play(random.choices(["hide_behind_book", "skirt_twirl"], [0.62, 0.38])[0], tag="interact")
        else:
            self._poke_reply()

    def on_double(self) -> None:
        self._touch()
        if self.idle_now():
            self.play("sunflower_stamp", tag="interact")
        else:
            self._poke_reply()

    def on_rapid(self) -> None:
        self._touch()
        if self.idle_now() or self.player.tag == "interact":
            if self.player.tag == "interact":
                self.play("knock_screen", when="end", tag="interact")
            else:
                self.play("knock_screen", tag="interact")
        else:
            self._poke_reply()

    def on_pat(self) -> None:
        self._touch()
        if self.idle_now() and self.cooled("pat", 35):
            self.play("happy_flower", tag="interact")

    # drag timing (frames of the 24 fps clips):
    #   drag_lift 0-17 is a standing wind-up -> start at 18, play 1.5x so she is airborne in ~1 s
    #   landing_float 0-100 keeps floating -> after a drag, land from LAND_FLOAT (still airborne,
    #   about to descend); a drag released before she got airborne lands from LAND_LOW
    LIFT_FROM = 18
    LIFT_AIRBORNE = 36
    LAND_FLOAT = 84
    LAND_LOW = 110
    LAND_DIZZY_CUT = 124     # landing_float: feet down and nearly standing
    DIZZY_FROM = 14          # dizzy: where the wobble actually starts

    def warm_drag(self) -> None:
        st = self.player.store
        st.prefetch("drag_lift", self.LIFT_FROM, 14, ttl=None)
        st.prefetch("drag_loop", 0, 10, ttl=None)
        st.prefetch("landing_float", self.LAND_FLOAT, 10, ttl=None)
        st.prefetch("landing_float", self.LAND_LOW, 10, ttl=None)
        st.prefetch("dizzy", self.DIZZY_FROM, 10, ttl=None)

    def on_drag_start(self) -> None:
        self._touch()
        self.dragging = True
        self._shaken = False
        self.card.raise_()
        self.card.collapse()
        if self.player.clip in ("drag_lift", "drag_loop") and self.player.pending is None:
            return                       # still up in the air from the last drag: keep floating
        if self.player.clip == "landing_float" and self.player.cur and self.player.cur.idx < 108:
            self.play("drag_loop", loop=True, blend=4, tag="drag")   # caught again before touching down
        else:
            self.play("drag_lift", start=self.LIFT_FROM, end=53, blend=3, rate=1.5, tag="drag",
                      on_end=self._after_lift)
        self.say(ACTION_LINES["drag_loop"], 2200)

    def _after_lift(self) -> None:
        if self.dragging:
            self.play("drag_loop", loop=True, blend=2, tag="drag")
        else:
            self._land(self.LAND_FLOAT, blend=2)

    def on_shaking(self) -> None:
        logging.info("shaken while dragging")
        self.say(random.choice(SHAKE_LINES), 1800)

    def on_drag_end(self, shaken: bool) -> None:
        logging.info("drag end shaken=%s", shaken)
        self.dragging = False
        self._shaken = shaken
        self.s.pos = [self.pet.x(), self.pet.y()]
        self.s.save()
        cur, pend = self.player.cur, self.player.pending
        if pend is not None and pend.clip == "drag_lift":
            self.player.cancel_pending()     # released before the lift even started
            if shaken:
                self.play("dizzy", blend=3, tag="dizzy")
            return
        if cur is not None and cur.clip == "drag_lift":
            self._land(self.LAND_LOW if cur.idx < self.LIFT_AIRBORNE else self.LAND_FLOAT, blend=4)
        elif cur is not None and cur.clip == "drag_loop":
            self._land(self.LAND_FLOAT, blend=4)
        else:                                # e.g. caught mid-landing and let go again at once
            self.player.cancel_pending()
            if shaken:
                self._shaken = False
                self.play("dizzy", blend=3, when="end", tag="dizzy")

    def _land(self, start: int, blend: int) -> None:
        shaken = getattr(self, "_shaken", False)
        # shaken: cut the landing right after touchdown and go straight into the dizzy spell
        self.play("landing_float", start=start, end=(self.LAND_DIZZY_CUT if shaken else None), blend=blend,
                  when="now", tag="drag", on_end=(self._after_landing_dizzy if shaken else None))
        if not shaken and self.cooled("land_line", 20):
            QTimer.singleShot(900, lambda: self.say(ACTION_LINES["landing_float"], 2200))

    def _after_landing_dizzy(self) -> None:
        self._shaken = False
        self.play("dizzy", start=self.DIZZY_FROM, blend=5, tag="dizzy")

    def on_card_toggle(self) -> None:
        self._touch()
        self.card.toggle()

    def _on_card_expanded(self, expanded: bool) -> None:
        if not expanded:
            return
        self.bubble.dismiss()
        if self.quota.age() > 60:
            self.quota.refresh()
        self.tokens.refresh()
        if self.idle_now() and self.cooled("watch", 90):
            self.play("pocket_watch", tag="interact")

    # ---- clip lifecycle ----------------------------------------------------------
    def _on_clip_started(self, clip: str, tag: str) -> None:
        if clip == "drag_lift":
            self._lift_to(self.FLOAT_HEAD_RISE, 950)
        elif clip == "drag_loop":
            self._lift_to(self.FLOAT_HEAD_RISE, 250)
        elif clip == "landing_float":
            cur = self.player.cur
            self._lift_to(0, 1500 if cur is not None and cur.idx < 100 else 600)
        elif self._lift > 0.5:
            self._lift_to(0, 300)
        if clip == IDLE:
            return
        line = ACTION_LINES.get(clip)
        if not line or clip in ("drag_lift", "drag_loop", "landing_float"):
            return
        if tag == "status":
            now = time.monotonic()
            important = clip in ("book_bloom", "spilled_ink", "question_sign", "receive_letter", "compress_booklet")
            if not important and (clip == self.last_status_line or now - self.last_status_line_at < 25):
                return
            self.last_status_line, self.last_status_line_at = clip, now
        elif tag == "idle_variant" and random.random() > 0.65:
            return
        self.say(line)

    def _on_clip_ended(self, clip: str, tag: str) -> None:
        now = time.monotonic()
        self.last_action_end = now
        if tag == "status":
            self.last_status_end = now
        if tag in ("idle_variant", "status", "interact"):
            self.next_idle_gap = random.uniform(40, 80)

    # ---- Claude Code ---------------------------------------------------------------
    def on_state(self, state: str, info: dict) -> None:
        self.card.set_state(state, info)
        if state in WORK_KINDS:
            self.work_kind = state
        elif state not in ("writing", "retry"):
            self.work_kind = None
        if state == "ask":
            self.ask_since = time.monotonic()
        self.reanchor()

    def on_activity(self, kind: str, info: dict) -> None:
        if not self.s.status_link:
            return
        if kind == "prompt":
            self.celebrate = False
            self.pending_once = ["receive_letter"]
        elif kind in ("error", "compact", "ask"):
            clip = STATUS_ACTION[kind]
            if clip not in self.pending_once:
                self.pending_once.append(clip)
        elif kind == "done":
            self.pending_once = [c for c in self.pending_once if c in ("spilled_ink",)]
            self.celebrate = True
            self.say_status_done()
        elif kind == "interrupted":
            self.pending_once.clear()
            self.celebrate = False

    def say_status_done(self) -> None:
        # the line pops when the celebration actually plays; if the pet is busy, show it now
        if not self.idle_now() and self.cooled("done_line", 10):
            self.say(ACTION_LINES["book_bloom"])

    def on_speed(self, v: float) -> None:
        self.card.set_speed(v)

    def on_quota(self, q: dict) -> None:
        self.card.set_quota(q)
        if q.get("status") != "ok":
            return
        for key in ("five_hour", "seven_day"):
            w = q.get(key)
            rem = remaining(w)
            if rem is not None and rem <= 10:
                k = (key, w.get("resets_at"))
                if self.panic_key != k:
                    self.panic_key = k
                    self.pending_panic = True
                break

    # ---- time ----------------------------------------------------------------------
    def _check_morning(self) -> None:
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        if self.s.last_morning != today:
            self.s.last_morning = today
            self.s.save()
            if 5 <= now.hour < 12:
                self.pending_time = "morning_light"

    # ---- main scheduler ---------------------------------------------------------------
    def set_hidden(self, hidden: bool) -> None:
        self.hidden = hidden

    def _supervise_work(self, now: float) -> bool:
        """While a work loop is held: keep it while Claude stays in that state, otherwise let it
        play out.  Returns True if a work loop is current (nothing else should start)."""
        cur = self.player.cur
        if cur is None or cur.hold is None or cur.tag != "status" or self.player.pending is not None:
            return False
        want = None
        if self.s.status_link and self.activity.active() and not (
                self.pending_once or self.celebrate or self.pending_panic):
            state = self.activity.current.state if self.activity.current else ""
            if state != "ask":
                want = STATUS_ACTION.get(self.work_kind or "")
        if want == cur.clip:
            self._work_change_since = None
        elif want is None:                    # finished, new task, question, error...: wrap up now
            self.player.release_hold()
        else:
            if self._work_change_since is None:
                self._work_change_since = now
            if now - self._work_change_since >= WORK_SWITCH_STABLE and now - self.work_started >= WORK_MIN_SHOW:
                self.player.release_hold()
        return True

    def _tick(self) -> None:
        if self.hidden or self.dragging:
            return
        now = time.monotonic()
        if self._supervise_work(now):
            return
        if not self.player.is_idle():
            return
        idle_for = now - self.last_action_end
        # 1) one-shot status actions (new task, error, compaction, question)
        if self.s.status_link and self.pending_once and idle_for > 0.6:
            clip = self.pending_once.pop(0)
            if clip == "question_sign" and self.activity.current and self.activity.current.state != "ask":
                return
            self.play(clip, when="sync", tag="status")
            return
        # 2) celebrate completion
        if self.celebrate and idle_for > 0.6:
            self.celebrate = False
            if self.s.status_link and self.cooled("bloom", 15):
                self.play("book_bloom", when="sync", tag="status")
                return
        # 3) quota running out
        if self.pending_panic and idle_for > 1.5:
            self.pending_panic = False
            self.play("watch_panic", when="sync", tag="status")
            return
        # 4) time of day
        if self.pending_time and idle_for > 2.0:
            clip, self.pending_time = self.pending_time, None
            self.play(clip, when="sync", tag="time")
            return
        hour = datetime.now().hour
        if (hour >= 23 or hour < 5) and self.activity.recent(300) and now - self.last_lamp > 90 * 60 and idle_for > 3:
            self.last_lamp = now
            self.play("lamp_reminder", when="sync", tag="time")
            return
        # 5) keep working actions going while Claude works
        if self.s.status_link and self.activity.active():
            state = self.activity.current.state if self.activity.current else ""
            if state == "ask":
                if now - self.ask_since > 25 and idle_for > 6:
                    self.ask_since = now
                    self.play("question_sign", when="sync", tag="status")
                return
            kind = self.work_kind
            clip = STATUS_ACTION.get(kind or "")
            if clip:
                gap = 2.5 if clip == self.last_status_clip else 0.8
                if now - max(self.last_status_end, self.last_action_end) >= gap:
                    self.last_status_clip = clip
                    self.work_started = now
                    self._work_change_since = None
                    self.play(clip, when="sync", tag="status", hold=WORK_LOOPS.get(clip))
            return
        # 6) long quiet: tidy the skirt once
        if self.s.idle_actions and not self.tidied and now - self.last_user > 600 and not self.activity.recent(600) \
                and idle_for > 30:
            self.tidied = True
            self.play("tidy_skirt", when="sync", tag="idle_variant")
            return
        # 7) idle variants
        if self.s.idle_actions and idle_for > self.next_idle_gap:
            choices = [c for c in IDLE_VARIANTS if c not in self.recent_idle[-3:]]
            clip = random.choice(choices or IDLE_VARIANTS)
            self.recent_idle.append(clip)
            self.play(clip, when="sync", tag="idle_variant")
            self.last_action_end = now        # avoid re-trigger while pending
            return
        # 8) random fixed lines
        if self.s.random_lines and now > self.next_random_line:
            self.next_random_line = now + random.uniform(300, 600)
            if not self.bubble.busy() and not self.activity.recent(120):
                self.say(random.choice(RANDOM_LINES), 5000)
