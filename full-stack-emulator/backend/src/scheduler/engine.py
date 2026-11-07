"""Single-owner state machine. No HTTP, hardware, threads or wall-clock comparisons.

Rows and journal entries are effects drained by the manager. A row effect must be
acknowledged before the manager handles another event.
"""
from collections import deque
from dataclasses import asdict

from .column_map import BACKEND_ONLY, normalize, tap_matches, value_matches
from .conditions import parse_duration
from .model import Refusal

ACTIVE = {"ARMED", "MOVING", "HOLDING", "TEARDOWN"}
OWNING = ACTIVE | {"LOADED", "OUT_OF_SYNC", "DONE"}


class SyncEngine:
    def __init__(self, settings):
        self.settings = settings
        self.state = "IDLE"
        self.reason = None
        self.step = None
        self.row = -1
        self.run_id = None
        self.stale_run_id = None
        self.last_feed_seq = None
        self.last_feed_event = None
        self.reachable = False
        self.unreachable_since = None
        self.last_success = None
        self.feed_error = None
        self.source = self.run = self.timeline = self.step_map = None
        self.gate = {"passed": False, "hash": None, "failures": []}
        self.effects = []
        self.recent = deque(maxlen=150)
        self.taps = []
        self.tap_buffer = []
        self.entered_at = self.hold_since = None
        self.start_seen = False
        self.period = None
        self.next_due = None
        self.pending_done = None
        self.legacy_identity = False
        self.deferred_pages = deque()

    def record(self, event, decision, detail=None):
        entry = dict(run_id=self.run_id, state=self.state, step=self.step, row=self.row,
                     event=event, feed_seq=self.last_feed_seq, decision=decision,
                     reason=self.reason, detail=detail or {})
        self.recent.append(entry)
        self.effects.append(("log", entry))

    def fail(self, reason, detail=None):
        if self.state == "OUT_OF_SYNC":
            return
        self.state, self.reason, self.pending_done = "OUT_OF_SYNC", reason, None
        self.record("OUT_OF_SYNC", "freeze last applied row", detail)

    def apply(self, row):
        if not 0 <= row < len(self.timeline.rows):
            raise Refusal(f"row {row} outside CSV")
        self.row = row
        self.effects.append(("row", self.timeline.rows[row]))

    def load(self, source, run, timeline, step_map, gate, stale_run_id, now, legacy_identity=False):
        if self.state in ACTIVE:
            raise Refusal("stop the synchronized run before loading another dataset")
        self.__init__(self.settings)
        self.source, self.run, self.timeline, self.step_map, self.gate = source, run, timeline, step_map, gate
        self.stale_run_id, self.state = stale_run_id, "LOADED"
        self.period = timeline.interval_s / run.factor
        self.next_due = now + self.period
        self.legacy_identity = legacy_identity
        self.record("LOAD", "hold row 0", {"source_hash": source.content_hash, "content_hash": run.content_hash,
                    "factor": run.factor, "gate": gate, "step_map": [asdict(s) for s in step_map.segments]})
        self.apply(0)

    def health(self, reachable, reason, now):
        if reachable:
            self.last_success = now
            self.unreachable_since = None
            self.feed_error = None
        elif self.unreachable_since is None:
            self.unreachable_since = now
        if not reachable and reason != self.feed_error:
            self.feed_error = reason
            self.record("FEED_ERROR", "retry; state preserved", {"reason": reason})
        marked = reachable or (self.reachable and now - self.unreachable_since < self.settings.unreachable_after_s)
        if self.reachable != marked:
            self.reachable = marked
            self.record("FEED_HEALTH", "reachable" if marked else "unreachable", {"reason": reason})

    def page(self, page, procedure_text, now):
        self.health(True, None, now)
        if self.pending_done:
            self.deferred_pages.append((page, procedure_text, now))
            return
        if not self.timeline:
            return
        if self.state == "LOADED":
            if page.state != "running" or page.run_id == self.stale_run_id:
                return
            self.run_id = page.run_id
            self.effects.append(("open_log", (self.run_id, self.run.text, procedure_text)))
            # A leading `note` is done about a millisecond after RUN_START --
            # Controller logs STEP_DONE 0 four milliseconds in -- so a one-second
            # poller can essentially never catch a generated procedure before
            # its opening note has finished. Refusing on that refuses every
            # run. A note holds row zero and produces no evidence, so joining
            # after one costs nothing; every other kind has consequences the
            # engine must see from the start. The skipped events still arrive
            # in this page, because a run change makes Controller replay from the
            # top, so the engine walks them instead of assuming them.
            opening_notes = 0
            for segment in self.step_map.segments:
                if segment.kind != "note":
                    break
                opening_notes += 1
            finished = [e.step for e in page.events if e.kind in ("STEP_DONE", "STEP_SKIP")]
            if (page.done is not None and page.done >= opening_notes) or any(
                    step is None or step >= opening_notes for step in finished):
                return self.fail("joined mid-run",
                                 {"done": page.done, "opening_notes": opening_notes})
            if page.done is not None:
                self.record("JOIN", "opening notes already done; no evidence is skipped",
                            {"done": page.done, "opening_notes": opening_notes})
            start = next((e for e in page.events if e.kind == "RUN_START"), None)
            if start is None:
                return self.fail("fresh RUN_START missing from feed")
            self.last_feed_seq = start.seq - 1
            if len(start.extra_fields) < 3:
                if not self.legacy_identity or procedure_text != self.run.text:
                    return self.fail("RUN_START requires content_hash, factor and cases_hash", {"fields": start.extra_fields})
                self.gate = {**self.gate, "enforced": False}
                self.record("GATE NOT ENFORCED", "legacy byte-for-byte procedure identity")
            else:
                content_hash, factor, cases_hash = start.extra_fields[:3]
                try:
                    factor = float(factor)
                except ValueError:
                    return self.fail("invalid RUN_START speed", {"factor": factor})
                checks = dict(expected_hash=self.run.content_hash, actual_hash=content_hash,
                              expected_factor=self.run.factor, actual_factor=factor,
                              expected_cases=self.gate["hash"], actual_cases=cases_hash, failures=self.gate["failures"])
                if content_hash != self.run.content_hash:
                    return self.fail("test identity mismatch", checks)
                if factor != self.run.factor:
                    return self.fail("speed factor mismatch", checks)
                if not self.gate["passed"] or cases_hash != self.gate["hash"]:
                    return self.fail("condition conformance gate mismatch", checks)
                self.gate = {**self.gate, "enforced": True}
            self.state = "ARMED"
            self.record("ARMED", "identity, speed and gate checked")
            self.effects.append(("run_start", self.run_id))
        elif self.run_id is not None and page.run_id != self.run_id:
            if self.state in ACTIVE or self.state == "DONE":
                self.fail("a different run started", {"old": self.run_id, "new": page.run_id})
            return
        if self.state not in ACTIVE | {"DONE", "OUT_OF_SYNC"}:
            return
        if self.last_feed_seq is not None and page.seq < self.last_feed_seq:
            return self.fail("feed sequence regressed", {"old": self.last_feed_seq, "new": page.seq})
        for position, event in enumerate(page.events):
            if self.last_feed_seq is not None and event.seq <= self.last_feed_seq:
                continue
            self.last_feed_seq = event.seq
            self.last_feed_event = asdict(event)
            self.event(event, now)
            if self.pending_done:
                from dataclasses import replace
                self.deferred_pages.appendleft((replace(page, events=page.events[position + 1:]), procedure_text, now))
                return
        # Header SEQ includes log lines omitted by the feed.
        self.last_feed_seq = page.seq
        if page.state == "finished":
            if self.state != "OUT_OF_SYNC":
                self.state, self.reason = "DONE", None
                self.record("RUN_HEADER", "finished after teardown")
            self.effects.append(("run_end", self.run_id))
        elif page.state in ("halted", "aborted", "leak", "unknown"):
            self.fail(f"Controller {page.state}")
            self.effects.append(("run_end", self.run_id))

    def event(self, event, now):
        self.record(event.kind, "received", asdict(event))
        if self.state not in ACTIVE:
            return
        if event.kind == "TEARDOWN" and event.extra == "start":
            self.state, self.pending_done = "TEARDOWN", None
            self.tap_buffer = []
            self.record(event.kind, "freeze; collect writes without checking")
            return
        if self.state == "TEARDOWN" or event.kind in ("RUN_START", "RUN_END", "TEARDOWN"):
            return
        if event.kind == "STEP_FAIL":
            return self.fail(f"Controller step {event.step} failed: {event.extra}")
        if event.kind == "STEP_START":
            if self.step is None and event.step == 0:
                self.enter(0, now)
            elif event.step != self.step or self.start_seen:
                return self.fail("step order", {"expected": self.step, "got": event.step, "event": event.kind})
            if not self.segment or (event.extra and event.extra != self.segment.kind):
                return self.fail("step kind differs from source", {"expected": self.segment.kind if self.segment else None, "got": event.extra})
            self.start_seen = True
        elif event.kind in ("STEP_DONE", "STEP_SKIP"):
            if event.step != self.step or (event.kind == "STEP_DONE" and not self.start_seen):
                return self.fail("step order", {"expected": self.step, "got": event.step, "event": event.kind})
            if event.kind == "STEP_DONE" and self.segment.expect:
                # The manager obtains a fresh tap batch before processing each feed
                # page. If feed delivery wins that race, allow one bounded tap poll.
                if not self.verify(now):
                    self.pending_done = (event, now + self.settings.feed_timeout_s + self.settings.tap_poll_s)
                    return
            self.advance(now, skipped=event.kind == "STEP_SKIP")
        elif event.kind == "ACTION_SENT" and self.segment and self.segment.expect:
            if event.step != self.step:
                return self.fail("ACTION_SENT step order", {"expected": self.step, "got": event.step})
            expected = self.segment.expect
            if expected.actuator in BACKEND_ONLY or expected.actuator == "valve.control_mode":
                # Backend state changes and hardwired valve modules have no write
                # protocol exposed by this rig. Feed dispatch is labelled as such;
                # it is never manufactured from a played CSV readback.
                import json
                actuator, separator, raw = event.extra.partition("=")
                try:
                    value = json.loads(raw) if separator else None
                except ValueError:
                    return self.fail("invalid ACTION_SENT JSON", {"extra": event.extra})
                if value is None and expected.actuator in ("cm.low_temp.arm", "cm.low_temp.disarm"):
                    value = expected.value
                if actuator != expected.actuator or not value_matches(expected, value):
                    return self.fail("ACTION_SENT differs from source step", {"expected": asdict(expected), "extra": event.extra})
                from .model import TapEvent
                self.tap(TapEvent(actuator, expected.target, value, now, "feed_dispatch", self.run_id), now)

    @property
    def segment(self):
        if self.step is None or self.step >= len(self.step_map.segments):
            return None
        return self.step_map.segments[self.step]

    def enter(self, index, now):
        self.step, self.entered_at, self.start_seen = index, now, False
        # Protocol writes may arrive before the polled STEP_START. Keep ordered,
        # unconsumed receipts from this armed run; each write can prove one action.
        self.taps = list(self.tap_buffer)
        self.pending_done = None
        if index >= len(self.step_map.segments):
            self.state, self.hold_since = "HOLDING", now
            self.record("STEPS_COMPLETE", "wait for teardown and terminal header")
            return
        segment = self.segment
        moving = segment.first_row is not None
        self.state = "MOVING" if moving else "HOLDING"
        self.hold_since = None if moving else now
        self.next_due = now + self.period
        self.apply(segment.first_row if moving else segment.hold_row)
        self.record("ENTER_STEP", "play" if moving else "hold", asdict(segment))

    def verify(self, now):
        expected = self.segment.expect
        dispatch = expected.actuator in BACKEND_ONLY or expected.actuator == "valve.control_mode"
        candidates = self.taps if dispatch else self.tap_buffer
        position = next((i for i, tap in enumerate(candidates) if tap_matches(expected, tap) and
                         (tap.source == "feed_dispatch") == dispatch), None)
        if position is not None:
            match = candidates[position]
            if not dispatch:
                # Different protocol/device producers can report out of order.
                # Preserve their receipts while consuming this device's stream.
                channel = lambda tap: (tap.source, tap.actuator.split(".")[0], dict(tap.target))
                self.tap_buffer = [tap for i, tap in enumerate(self.tap_buffer)
                                   if i > position or channel(tap) != channel(match)]
            evidence = match.source
            self.record("DISPATCH_CHECK" if evidence == "feed_dispatch" else "WIRE_CHECK", "pass", {"expected": asdict(expected), "seen": [asdict(t) for t in self.taps],
                        "evidence": evidence, "consumed_through": asdict(match)})
            return True
        return False

    def advance(self, now, skipped=False):
        segment = self.segment
        if skipped:
            self.tap_buffer = []
        if not skipped and segment.last_row is not None and self.row < segment.last_row:
            count = segment.last_row - self.row
            self.apply(segment.hold_row)
            self.record("JUMP", "Controller finished first", {"rows_skipped": count})
        self.record("STEP_SKIP" if skipped else "STEP_DONE", "advance")
        self.enter(self.step + 1, now)

    def tap(self, tap, now):
        if not self.timeline:
            return
        self.record("TAP", "observed", asdict(tap))
        if self.state not in ("ARMED", "MOVING", "HOLDING"):
            return
        if tap.run_id is not None and tap.run_id != self.run_id:
            return
        if tap.source == "feed_dispatch":
            self.taps.append(tap)
            return
        if len(self.tap_buffer) >= 4096:
            return self.fail("unconsumed command evidence overflow")
        self.tap_buffer.append(tap)
        self.taps.append(tap)
        if self.pending_done and self.verify(now):
            self.advance(now)
            self.resume_pages(now)

    def resume_pages(self, now):
        while self.deferred_pages and not self.pending_done:
            page, procedure, _received = self.deferred_pages.popleft()
            self.page(page, procedure, now)

    def tick(self, now):
        if not self.timeline or self.state == "IDLE":
            return
        if self.unreachable_since is not None:
            self.health(False, self.feed_error, now)
        if self.pending_done:
            if now > self.pending_done[1]:
                self.fail("wire check failed: no matching write", {"expected": asdict(self.segment.expect), "seen": [asdict(t) for t in self.taps]})
                self.resume_pages(now)
            return
        if self.state in ("MOVING", "HOLDING"):
            segment = self.segment
            if segment:
                step = self.run.steps[self.step]
                limit = parse_duration(step["duration"]) if segment.kind == "wait" else parse_duration(step["timeout"]) if segment.kind == "condition" else self.settings.action_hold_limit_s
                # Run YAML already contains scaled durations.
                if self.hold_since is not None and now - self.hold_since > limit + self.settings.hold_grace_s:
                    return self.fail(f"Controller silent on step {self.step}", {"held_for_s": now - self.hold_since})
            elif now - self.entered_at > self.settings.action_hold_limit_s + self.settings.hold_grace_s:
                return self.fail("Controller silent after final step")
        if now < self.next_due or self.state == "TEARDOWN":
            return
        late = now - self.next_due
        if late > self.period / 2:
            self.record("LATE_TICK", "missed ticks not replayed in a burst", {"late_s": late})
        self.next_due += (int(late // self.period) + 1) * self.period
        if self.state == "MOVING":
            if self.row < self.segment.last_row:
                self.apply(self.row + 1)
            else:
                self.state, self.hold_since = "HOLDING", now
                self.record("BARRIER", "hold until STEP_DONE")
                self.apply(self.row)
        elif self.state in OWNING and self.row >= 0:
            self.apply(self.row)

    def snapshot(self):
        segment = self.segment if self.step_map else None
        return dict(state=self.state, reason=self.reason, run_id=self.run_id, stale_run_id=self.stale_run_id,
                    step=self.step, kind=segment.kind if segment else None, row=self.row,
                    row_count=len(self.timeline.rows) if self.timeline else 0,
                    rows_in_step=(segment.last_row - segment.first_row + 1) if segment and segment.first_row is not None else 0,
                    timestamp=self.timeline.rows[self.row].timestamp if self.timeline and self.row >= 0 else None,
                    factor=self.run.factor if self.run else None, reachable=self.reachable,
                    unreachable_since=self.unreachable_since, last_feed_seq=self.last_feed_seq,
                    feed_error=self.feed_error,
                    last_feed_event=self.last_feed_event, gate=self.gate,
                    step_map=[asdict(s) for s in self.step_map.segments] if self.step_map else [],
                    warnings=list(self.step_map.warnings) if self.step_map else [], recent=list(self.recent))
