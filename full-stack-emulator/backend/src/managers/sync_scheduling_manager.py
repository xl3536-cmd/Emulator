"""Async actor around the pure scheduler; all I/O runs outside the event loop.

HTTP producers and protocol callbacks enqueue observations. Only _run changes the
engine and its journal. Commands use futures so API replies follow completed work.
"""
import asyncio
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import time
import threading
import uuid

from src.scheduler.column_map import BACKEND_ONLY
from src.scheduler.conditions import evaluate_condition, number
from src.scheduler.config import Settings
from src.scheduler.conformance import BUNDLED_CASES, check_cases
from src.scheduler.csv_timeline import load_timeline
from src.scheduler.engine import ACTIVE, OWNING, SyncEngine
from src.scheduler.feed import FeedSource, FeedUnavailable
from src.scheduler.mocker_client import MockerError, actuator_for, step_value_for, ARCTIC_WORKING_MODES
from src.scheduler.model import Refusal, TapEvent
from src.scheduler.rig import (CompositeRigOutput, NATIVE, POINT_TRANSPORT, mocker_owns,
                               output_bindings, pump_recording_prefixes)
from src.scheduler.startup import build_startup_plan
from src.scheduler.step_mapper import build_step_map
from src.scheduler.synclog import SyncLog
from src.scheduler.testfile import load_procedure, select_run_procedure
from src.sensors.rtd.frame_utils import active_equation, code_to_resistance, temperature_to_code
from src.sensors.grundfos.points import validate_edit as validate_pump_edit

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Observation:
    generation: int
    value: object


class SyncSchedulingManager:
    def __init__(self, emulator, settings=None):
        self.emulator = emulator
        self.settings = settings or Settings.from_env()
        self.engine = SyncEngine(self.settings)
        self.rig = CompositeRigOutput(emulator, self.settings)
        self.feed = FeedSource(self.settings)
        self.journal = SyncLog(self.settings.log_dir)
        self.queue = asyncio.Queue(maxsize=4096)
        self.task = None
        self.producers = []
        self.loop = None
        self._published = self.engine.snapshot()
        self._tick_pending = False
        self._overflow = False
        self._rig_failed = False
        self._last_header = None
        self._report = None
        self._applied_row = -1
        self._original_rtd_bits = None
        self._original_rtd_source = "manual"
        self._original_rtd_sources = {}
        self._applied_at = None
        self._applied_monotonic = None
        self._preparing = False
        self._mocker_commands = {}
        self._manual_lock = threading.RLock()
        self._generation = 0

    @property
    def owns_outputs(self):
        return self._preparing or (self._published["state"] in (OWNING | {"PREPARING"}) and self._published.get("row_count", 0) > 0)

    def require_manual_access(self):
        if self.owns_outputs:
            raise Refusal("Synchronized scheduling owns the rig. Stop Controller and clear the synchronized dataset before manual changes.")

    @contextmanager
    def manual_access(self):
        with self._manual_lock:
            self.require_manual_access()
            yield

    def _wait_for_manual_writes(self):
        with self._manual_lock:
            pass

    async def start(self):
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.create_task(self._run(), name="sync-scheduler-owner")
        self.producers = [asyncio.create_task(self._clock(), name="sync-clock")]
        self.emulator.grundfos_manager.write_sink = self._pump_write
        self.emulator.arctic_hp_manager.write_sink = self._arctic_write

    async def close(self):
        if self.task:
            try:
                await self.command("shutdown")
            except Exception:
                logger.exception("Scheduler shutdown failed")
                self.task.cancel()
        for task in self.producers:
            task.cancel()
        await asyncio.gather(*self.producers, return_exceptions=True)
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        self.task = None
        self.emulator.grundfos_manager.write_sink = None
        self.emulator.arctic_hp_manager.write_sink = None

    async def command(self, action, payload=None):
        if not self.task or self.task.done():
            raise Refusal("synchronized scheduler is not running")
        future = asyncio.get_running_loop().create_future()
        await self.queue.put(("command", (action, payload, future)))
        return await asyncio.shield(future)

    def snapshot(self):
        status = dict(self._published)
        applied_monotonic = status.pop('_applied_monotonic', None)
        return {**status, "owns_outputs": self.owns_outputs,
                "applied_at": status.get('applied_at'),
                "output_age_s": max(0, time.monotonic() - applied_monotonic)
                if applied_monotonic is not None else None}

    def build(self, payload):
        for key in ("csv_text", "source_yaml", "run_yaml"):
            if len((payload.get(key) or "").encode("utf-8")) > self.settings.max_upload_bytes:
                raise Refusal(f"{key} exceeds {self.settings.max_upload_bytes // 1024 // 1024} MB")
        source = load_procedure(payload["source_yaml"], payload["source_filename"])
        run = select_run_procedure(source, payload.get("run_yaml"), payload.get("run_filename"))
        timeline = load_timeline(payload["csv_text"], self.settings)
        mapping = build_step_map(source, timeline, self.settings, pump_prefixes=pump_recording_prefixes(self.emulator.config))
        cases_path = self.settings.library_path / "condition-cases"
        gate = check_cases(cases_path if cases_path.is_dir() else BUNDLED_CASES)
        bindings, warnings, errors = output_bindings(self.emulator.config, timeline, self.settings.mocker_families, payload.get("excluded_rtd", []))
        startup = build_startup_plan(self.emulator.config, timeline, self.settings.mocker_families)
        errors.extend(startup['errors'])
        warnings.extend(startup['warnings'])
        if not gate["passed"]:
            errors.append("shared condition cases failed: " + ", ".join(f["id"] for f in gate["failures"]))
        for binding in bindings:
            if binding.family != "pump":
                continue
            for row in timeline.rows:
                value = number(row.values.get(binding.column))
                try:
                    if value is None:
                        raise Refusal("unreadable measurement cannot be represented on a local pump input")
                    validate_pump_edit(binding.field, value * binding.scale)
                except ValueError as exc:
                    errors.append(f"pump {binding.device}, row {row.index}, {binding.column}: {exc}")
                    break
        active_sensors = {s.sensor_name: s for s in self.emulator.config.rtd.sensors
                          if any(b.family == "rtd" and b.device == s.sensor_name for b in bindings)}
        for name, sensor in active_sensors.items():
            a, b = active_equation(sensor)
            if abs(a) < 1e-9:
                errors.append(f"RTD {name}: calibration equation has zero slope")
                continue
            minimum, maximum = sorted((a * sensor.min_res_ohms + b, a * sensor.max_res_ohms + b))
            bad = next((r for r in timeline.rows if number(r.values.get(name)) is not None and
                        not minimum <= float(r.values[name]) <= maximum), None)
            if bad:
                errors.append(f"RTD {name}: row {bad.index} temperature {bad.values[name]} °C is outside calibrated range {minimum:g}–{maximum:g} °C")
        def referenced(condition):
            return set(condition.get("sensors", [])) | ({condition["sensor"]} if "sensor" in condition else set()) | set().union(
                *(referenced(c) for group in ("all", "any") for c in condition.get(group, [])))
        for step, segment in zip(source.steps, mapping.segments):
            if step["kind"] != "condition":
                continue
            sensors = referenced(step)
            if not sensors <= active_sensors.keys():
                errors.append(f"step {segment.step}: condition sensors {sorted(sensors - active_sensors.keys())} have no active RTD output")
                continue
            values = dict(timeline.rows[segment.hold_row].values)
            for name in sensors:
                sensor = active_sensors[name]
                if number(values.get(name)) is None:
                    continue
                code = temperature_to_code(sensor, float(values[name]))
                a, b = active_equation(sensor)
                values[name] = a * code_to_resistance(sensor, code) + b
            if evaluate_condition(step, values) != "met":
                errors.append(f"step {segment.step}: hold row {segment.hold_row} cannot satisfy its condition after RTD quantization; review calibration and board resolution")
        dispatch = sorted({s.get("actuator") for s in source.steps if s.get("actuator") in BACKEND_ONLY or s.get("actuator") == "valve.control_mode"})
        if dispatch:
            warnings.append("Dispatch-only verification (no physical write proof): " + ", ".join(dispatch))
        # No fractional Arctic command can be confirmed by a whole-degree device.
        for step in source.steps:
            if step.get("actuator") == "arctic.temp_source" and not mocker_owns(
                    self.settings.mocker_families, "arctic", "esp32-http"):
                errors.append("arctic.temp_source requires the mocker; the local RTU emulator does not observe ESP32 HTTP writes")
            if step.get("actuator", "").startswith("arctic.setpoint.") and float(step["value"]) != round(float(step["value"])):
                errors.append(f"{step['actuator']}: fractional °C command {step['value']} cannot be confirmed by a whole-degree Arctic register")
        report = dict(name=source.name, source_hash=source.content_hash, content_hash=run.content_hash,
                      factor=run.factor, row_count=len(timeline.rows), duration_s=timeline.rows[-1].t,
                      csv_filename=payload.get("csv_filename"), source_filename=payload["source_filename"],
                      run_filename=payload.get("run_filename") or payload["source_filename"],
                      startup=startup, gate=gate, step_map=[asdict(s) for s in mapping.segments],
                      preserve_mocker_faults=payload.get("preserve_mocker_faults", False), reset_mocker=payload.get("reset_mocker", False),
                      bindings=[asdict(b) for b in bindings], warnings=list(mapping.warnings) + warnings,
                      blockers=errors, valid=not errors)
        return source, run, timeline, mapping, gate, bindings, report

    async def preview(self, payload):
        return (await asyncio.to_thread(self.build, payload))[-1]

    def _thread_tap(self, event):
        if not self.loop or self.loop.is_closed():
            return
        generation = self._generation
        def enqueue():
            try:
                self.queue.put_nowait(("tap", Observation(generation, event)))
            except asyncio.QueueFull:
                self._overflow = True
        self.loop.call_soon_threadsafe(enqueue)

    def _pump_write(self, pid, data):
        actuator = {(14, 0): "pump.control_mode", (14, 1): "pump.operating_mode", (1, 0): "pump.setpoint"}.get((data.get("type"), data.get("instance")))
        if actuator and data.get("value") is not None:
            self._thread_tap(TapEvent(actuator, {"pump_id": pid}, data["value"], time.monotonic(), "bacnet_write"))

    def _arctic_write(self, device_id, address, raw):
        # Holding registers only: this sink is the local Modbus RTU server's.
        # Drop them solely when the mocker owns that wire too, which would make
        # these writes a second, unattributable copy of the same command.
        if mocker_owns(self.settings.mocker_families, "arctic", NATIVE):
            return
        actuator = {2000: "arctic.power", 2001: "arctic.mode", 2002: "arctic.setpoint.cooling", 2004: "arctic.setpoint.hot_water"}.get(address)
        if actuator:
            value = ARCTIC_WORKING_MODES.get(raw) if address == 2001 else bool(raw) if address == 2000 else raw
            self._thread_tap(TapEvent(actuator, {"device_id": device_id}, value, time.monotonic(), "modbus_write"))

    async def _clock(self):
        due = time.monotonic()
        while True:
            due += .1
            await asyncio.sleep(max(0, due - time.monotonic()))
            now = time.monotonic()
            if now - due > .1:
                due += int((now - due) / .1) * .1
            if not self._tick_pending:
                self._tick_pending = True
                await self.queue.put(("tick", now))

    async def _poll_feed(self):
        generation = self._generation
        since, previous_run = None, None
        backoff = self.settings.feed_poll_s
        procedures = {}
        while True:
            try:
                # `previous_run` travels with the cursor so Controller can recognise a
                # bookmark from an earlier run and replay the new one instead of
                # refusing it. The re-poll below stays as the fallback for a
                # controller that ignores `run`.
                page = await asyncio.to_thread(self.feed.poll, since, previous_run)
                if page.run_id != previous_run:
                    page = await asyncio.to_thread(self.feed.poll, None, None)
                procedure = procedures.get(page.run_id)
                if page.run_id and procedure is None and page.state == "running":
                    procedure = await asyncio.to_thread(self.feed.procedure, page.run_id)
                    procedures = {page.run_id: procedure}
                since, previous_run = page.seq, page.run_id
                await self.queue.put(("page", Observation(generation, (page, procedure))))
                backoff = self.settings.feed_poll_s
            except FeedUnavailable as exc:
                if exc.reset_cursor:
                    # Drop the run bookmark with the cursor. Keeping it would
                    # send the same rejected pair again on the next poll.
                    since, previous_run = None, None
                await self.queue.put(("health", Observation(generation, str(exc))))
                backoff = min(self.settings.feed_backoff_max_s, max(self.settings.feed_poll_s, backoff * 1.5))
            except (Refusal, UnicodeError) as exc:
                await self.queue.put(("failure", Observation(generation, str(exc))))
            await asyncio.sleep(backoff)

    async def _poll_tap(self):
        generation = self._generation
        while True:
            try:
                result = await asyncio.to_thread(self.rig.tap.poll)
                await self.queue.put(("mocker_tap", Observation(generation, result)))
            except MockerError as exc:
                await self.queue.put(("failure", Observation(generation, f"mocker write tap: {exc}")))
            await asyncio.sleep(self.settings.tap_poll_s)

    async def _prepare(self, payload):
        if self.engine.state in ACTIVE or self.engine.timeline:
            raise Refusal("clear the existing synchronized dataset before preparing another")
        built = await asyncio.to_thread(self.build, payload)
        source, run, timeline, mapping, gate, bindings, report = built
        if report["blockers"]:
            raise Refusal("; ".join(report["blockers"]))
        self.rig.configure(bindings, run.factor)
        await asyncio.to_thread(self.rig.check_ready, check_pumps=False)
        baseline = await asyncio.to_thread(self.feed.poll, None)
        if baseline.state == "running":
            raise Refusal(f"Controller run {baseline.run_id} is already running; prepare before starting a fresh run")
        if self.rig.uses_mocker:
            if not payload.get("preserve_mocker_faults", False):
                await asyncio.to_thread(self.rig.control.clear_faults)
        self._original_rtd_bits = [list(bits) for bits in self.emulator.rtd_manager.sensor.driver.board_bits]
        self._original_rtd_source = self.emulator.rtd_manager.sensor.output_source
        self._original_rtd_sources = dict(getattr(self.emulator.rtd_manager.sensor, "sensor_sources", {}))
        self._generation += 1
        self._report, self._last_header = report, baseline
        self._rig_failed = False
        self._applied_row = -1
        self._mocker_commands = {}
        await asyncio.to_thread(self.journal.open, "prepared-" + uuid.uuid4().hex[:12], run.text, "")
        self.engine.load(source, run, timeline, mapping, gate, baseline.run_id, time.monotonic(), payload.get("legacy_identity", False))
        self.engine.record('INITIALIZE', 'assert the attested baseline and enable Grundfos BusControl', report.get('startup', {}))
        self._publish()
        try:
            # The feed baseline above is checked before starting adapters or
            # changing outputs. Preview remains completely free of these effects.
            await asyncio.to_thread(self.rig.apply_baseline, report.get('startup', {}), payload.get('reset_mocker', False))
            await asyncio.to_thread(self.rig.check_ready)
            if self.rig.uses_mocker:
                # Initialization cannot prove a controller command. Drain all
                # earlier bus/mock traffic before accepting the fresh run.
                await asyncio.to_thread(self.rig.tap.poll)
        except Exception as exc:
            self._rig_failed = True
            self.engine.fail(f'baseline initialization failed: {exc}', {'partial_output_possible': True})
            self.engine.effects = [(kind, value) for kind, value in self.engine.effects if kind != 'row']
        await self._effects()
        if self.engine.state == "OUT_OF_SYNC":
            raise Refusal(self.engine.reason)
        self.producers.append(asyncio.create_task(self._poll_feed(), name="controller-sync-feed"))
        if self.rig.uses_mocker:
            self.producers.append(asyncio.create_task(self._poll_tap(), name="mocker-write-tap"))

    async def _effects(self):
        while self.engine.effects:
            kind, payload = self.engine.effects.pop(0)
            try:
                if kind == "log":
                    await asyncio.to_thread(self.journal.write, payload)
                elif kind == "row" and not self._rig_failed:
                    await asyncio.to_thread(self.rig.apply_row, payload)
                    self._applied_row = payload.index
                    self._applied_at = datetime.now(timezone.utc).isoformat()
                    self._applied_monotonic = time.monotonic()
                elif kind == "open_log":
                    await asyncio.to_thread(self.journal.open, *payload)
                    await asyncio.to_thread(self.journal.write, {"event": "CONTEXT", "report": self._report,
                                          "settings": {"controller": self.settings.base_url, "mocker": self.settings.mocker_url,
                                                       "families": self.settings.mocker_families}})
                elif kind == "run_start":
                    await asyncio.to_thread(self.rig.start_run, payload)
                elif kind == "run_end":
                    await asyncio.to_thread(self.rig.end_run, payload)
            except Exception as exc:
                logger.exception("Scheduler effect %s failed for run=%s row=%s", kind, self.engine.run_id, self.engine.row)
                if kind == "log":
                    self.engine.fail(f"sync log write failed: {exc}")
                    self.engine.effects.clear()  # Cannot log a journal failure to itself.
                    self._rig_failed = True
                    break
                if kind == "row":
                    self._rig_failed = True
                    self.engine.row = self._applied_row
                self.engine.fail(f"{kind} failed: {exc}", {"last_complete_row": self._applied_row, "partial_output_possible": kind == "row"})
                self.engine.effects = [(k, value) for k, value in self.engine.effects if k not in ("row", "run_start")]

    async def _clear(self):
        if not self.engine.timeline:
            return
        if self._last_header and self._last_header.state == "running":
            raise Refusal("stop Controller before clearing synchronized outputs")
        self._generation += 1
        if self.rig.run_id:
            await asyncio.to_thread(self.rig.end_run, self.rig.run_id)
        await asyncio.to_thread(self.rig.release)
        if self._original_rtd_bits is not None:
            def restore():
                sensor = self.emulator.rtd_manager.sensor
                with getattr(sensor, 'lock', nullcontext()):
                    for index, bits in enumerate(self._original_rtd_bits):
                        sensor.driver.set_board_bits(index, bits)
                    sensor.output_source = self._original_rtd_source
                    sensor.sensor_sources = dict(self._original_rtd_sources)
                    sensor._push_current_frame()
            await asyncio.to_thread(restore)
        for task in self.producers[1:]:
            task.cancel()
        await asyncio.gather(*self.producers[1:], return_exceptions=True)
        self.producers = self.producers[:1]
        self.engine.record("CLEAR", "release outputs")
        await self._effects()
        await asyncio.to_thread(self.journal.close)
        self.engine = SyncEngine(self.settings)
        self._report = None
        self._applied_row = -1
        self._applied_at = None
        self._applied_monotonic = None
        self.rig.last_values = {}
        self.rig.bindings = ()
        self._original_rtd_bits = None
        self._mocker_commands = {}
        self._rig_failed = False

    def _publish(self):
        # Display only an acknowledged complete row. A failed application may
        # have changed some outputs, but must not present its target as applied.
        csv_row = None
        timeline = self.engine.timeline
        if timeline is not None and 0 <= self._applied_row < len(timeline.rows):
            applied = timeline.rows[self._applied_row]
            csv_row = dict(index=applied.index, timestamp=applied.timestamp,
                           values=dict(applied.values))
        self._published = {**self.engine.snapshot(), "state": "PREPARING" if self._preparing else self.engine.state, "report": self._report, "applied_row": self._applied_row,
                           "applied_at": self._applied_at, "_applied_monotonic": self._applied_monotonic,
                           "csv_row": csv_row,
                           "output_values": self.rig.last_values, "log_path": str(self.journal.path) if self.journal.path else None,
                           "mocker_commands": dict(self._mocker_commands), "output_failed": self._rig_failed,
                           "mocker_valid_for_s": max(5.0, 3 * self.settings.row_interval_s / self.rig.factor) if self.rig.uses_mocker else None,
                           "controller_state": self._last_header.state if self._last_header else None,
                           "settings": {"controller_base_url": self.settings.base_url, "mocker_url": self.settings.mocker_url,
                                        "mocker_families": self.settings.mocker_families,
                                        "library_path": str(self.settings.library_path)}}

    async def _run(self):
        while True:
            kind, payload = await self.queue.get()
            now, future = time.monotonic(), None
            shutdown = False
            try:
                if isinstance(payload, Observation):
                    if payload.generation != self._generation:
                        continue
                    payload = payload.value
                if self._overflow:
                    self._overflow = False
                    self.engine.fail("scheduler event queue overflow; command evidence was lost")
                if kind == "command":
                    action, data, future = payload
                    if action == "prepare":
                        self._preparing = True
                        try:
                            await asyncio.to_thread(self._wait_for_manual_writes)
                            await self._prepare(data)
                        finally:
                            self._preparing = False
                    elif action == "stop":
                        if not self.engine.timeline:
                            raise Refusal("no synchronized dataset is loaded")
                        self.engine.fail("operator stopped synchronized replay")
                    elif action == "clear":
                        await self._clear()
                    elif action == "shutdown":
                        self.engine.record("SHUTDOWN", "freeze outputs and close run control")
                        if self.rig.run_id:
                            await asyncio.to_thread(self.rig.end_run, self.rig.run_id)
                        shutdown = True
                elif kind == "tick":
                    self._tick_pending = False
                    self.engine.tick(now)
                elif kind == "page":
                    self._last_header = payload[0]
                    self.engine.page(*payload, now)
                elif kind == "tap":
                    self.engine.tap(payload, now)
                elif kind == "mocker_tap":
                    if payload.gap and self.owns_outputs:
                        self.engine.fail(f"mocker write-log gap: {payload.gap_reason}")
                    for entry in payload.undelivered:
                        self.engine.record("UNDELIVERED_WRITE", "not evidence", entry)
                    for entry in payload.entries:
                        transport = POINT_TRANSPORT.get((entry.get("family"), entry.get("point")), NATIVE)
                        if not mocker_owns(self.settings.mocker_families, entry.get("family"), transport):
                            self.engine.record("IGNORED_WRITE", "transport is not assigned to mocker",
                                               {**entry, "transport": transport})
                            continue
                        if entry.get("run_id") == self.engine.run_id and self.engine.run_id is not None:
                            self._mocker_commands[entry["key"]] = {"value": entry.get("value"), "seq": entry["seq"], "observed": now}
                        actuator = actuator_for(entry)
                        if actuator:
                            self.engine.tap(TapEvent(actuator, {"device_id": entry["device_id"]}, step_value_for(entry),
                                                     now, "mocker_write", entry.get("run_id")), now)
                elif kind == "health":
                    self.engine.health(False, payload, now)
                elif kind == "failure":
                    self.engine.fail(payload)
                await self._effects()
                self._publish()
                if future and not future.done():
                    future.set_result(self.snapshot())
            except Exception as exc:
                if isinstance(exc, Refusal):
                    logger.warning("Scheduler event %s refused: %s", kind, exc)
                else:
                    logger.exception("Scheduler event %s failed: %s", kind, exc)
                if future and not future.done():
                    # Never expose the actor's live traceback frames to a caller.
                    # Consumers may clear tracebacks when handling an exception.
                    self._publish()
                    future.set_exception(Refusal(str(exc)) if isinstance(exc, Refusal) else RuntimeError(str(exc)))
                else:
                    self.engine.fail(f"scheduler {kind}: {exc}")
                    await self._effects()
                self._publish()
            finally:
                self.queue.task_done()
            if shutdown:
                await asyncio.to_thread(self.journal.close)
                return
