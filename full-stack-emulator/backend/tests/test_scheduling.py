"""Deterministic scheduler checks. No app singleton, sockets, subprocesses or Pi."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.scheduler.column_map import expected_write, tap_matches
from src.scheduler.conditions import evaluate_condition, parse_duration
from src.scheduler.config import Settings
from src.scheduler.conformance import check_cases
from src.scheduler.csv_timeline import load_timeline
from src.scheduler.engine import SyncEngine
from src.scheduler.feed import FeedSource, FeedUnavailable, parse_page
from src.scheduler.model import FeedEvent, FeedPage, Refusal, Row, TapEvent
from src.scheduler.mocker_client import MeasuredPusher, MockerClient, MockerContractError, MockerRejected, WriteTap, actuator_for, step_value_for
from src.scheduler.rig import (CompositeRigOutput, NATIVE, POINT_TRANSPORT, PUMP_MEASUREMENTS,
                               PUSH_POINTS, mocker_owns, output_bindings)
from src.scheduler.step_mapper import build_step_map
from src.scheduler.testfile import Procedure, load_procedure, select_run_procedure


def timeline(values):
    header = list(values[0])
    import csv
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["Timestamp", *header])
    from datetime import datetime, timedelta
    for index, readings in enumerate(values):
        writer.writerow([(datetime(2026, 1, 1) + timedelta(seconds=index * 60)).isoformat(), *[readings.get(h, "") for h in header]])
    return load_timeline(stream.getvalue())


def procedure(steps):
    return Procedure("test", tuple(steps), "12345678", 1, "test YAML", {"steps": steps})


def action(value=25, pump=1):
    return dict(kind="action", actuator="pump.setpoint", target={"pump_id": pump}, value=value)


def feed_event(seq, kind, step=None, extra="", fields=()):
    return FeedEvent(seq, float(seq), kind, step, extra, fields)


class InputTests(unittest.TestCase):
    def test_shared_cases_all_pass(self):
        gate = check_cases()
        self.assertTrue(gate["passed"], gate["failures"])
        self.assertEqual(gate["counts"], {"instant": 30, "dwell": 9, "durations": 16})

    def test_csv_quoted_modes_and_unreadable_cells(self):
        data = 'Timestamp,T1,TESC_Control_Mode\n2026-01-01 00:00:00,--,"A, B"\n2026-01-01 00:01:00,0,"C, D"\n'
        rows = load_timeline(data).rows
        self.assertIsNone(rows[0].values["T1"])
        self.assertEqual(rows[0].values["TESC_Control_Mode"], "A, B")
        self.assertEqual(evaluate_condition({"sensor": "T1", "above": -1}, rows[1].values), "met")

    def test_csv_cadence_and_shape_refusals(self):
        for data in ('Timestamp,T1\n2026-01-01 00:00:00,1\n2026-01-01 00:02:00,2',
                     'Timestamp,T1,T1\n2026-01-01 00:00:00,1,2',
                     'Timestamp,T1\n2026-01-01 00:00:00,1,2',
                     'Timestamp,T1\ninvalid,1'):
            with self.subTest(data=data), self.assertRaises(Refusal):
                load_timeline(data)

    def test_nonfinite_readings_fail_closed(self):
        for value in (True, "NaN", "Infinity", None, ""):
            self.assertEqual(evaluate_condition({"sensor": "T1", "above": 0}, {"T1": value}), "unreadable")

    def test_yaml_duplicate_keys_aliases_and_accelerated_source_refused(self):
        for text in ('schema_version: 1\nname: A\nname: B\nsteps: [{kind: note}]',
                     'schema_version: 1\nsteps: &steps [*steps]',
                     'schema_version: 1\naccelerated: {factor: 60}\nsteps: [{kind: note}]'):
            with self.subTest(text=text), self.assertRaises(Refusal):
                load_procedure(text, "test__12345678.yaml")

    def test_accelerated_semantics_verified_and_metadata_normalized(self):
        source = load_procedure('schema_version: 1\nsteps:\n- {kind: action, actuator: cm.low_temp.sub_mode, value: dual}\n- {kind: wait, duration: 60s, note: original}', "test__12345678.yaml")
        run = 'schema_version: 1\naccelerated: {factor: 60, source_hash: "12345678"}\nsteps:\n- {kind: action, actuator: cm.low_temp.sub_mode, target: {}, value: dual}\n- {kind: wait, duration: 1, note: advisory}'
        self.assertEqual(select_run_procedure(source, run, "run__87654321.yaml").factor, 60)
        with self.assertRaises(Refusal):
            select_run_procedure(source, run.replace('duration: 1', 'duration: 2'), "run__87654321.yaml")


class MapperTests(unittest.TestCase):
    def test_actions_lead_in_wait_condition_and_note(self):
        data = timeline([{"Pump_1_UserSetPoint": v, "T1": t} for v, t in [(0, 1), (25, 1), (25, 1), (25, 5), (25, 5), (25, 5)]])
        test = procedure([action(), {"kind": "wait", "duration": "2m"},
                          {"kind": "condition", "all": [{"sensor": "T1", "above": 3}], "dwell": "2m", "timeout": "10m"}, {"kind": "note"}])
        mapped = build_step_map(test, data)
        self.assertEqual((mapped.segments[0].lead_in_rows, mapped.segments[0].hold_row), (1, 0))
        self.assertEqual((mapped.segments[1].first_row, mapped.segments[1].last_row), (1, 2))
        self.assertEqual((mapped.segments[2].first_row, mapped.segments[2].last_row), (3, 5))
        self.assertEqual(mapped.segments[3].hold_row, 5)

    def test_wait_actuator_change_is_refused(self):
        data = timeline([{"Pump_1_UserSetPoint": v} for v in (25, 25, 50)])
        with self.assertRaisesRegex(Refusal, 'step 1.*changes inside wait at row 2'):
            build_step_map(procedure([action(), {"kind": "wait", "duration": "3m"}]), data)

    def test_wait_short_csv_and_zero_rows_refused(self):
        data = timeline([{"T1": 1}])
        for duration in ("2m", "1s"):
            with self.subTest(duration=duration), self.assertRaises(Refusal):
                build_step_map(procedure([{"kind": "wait", "duration": duration}]), data)

    def test_condition_unreadable_resets_dwell(self):
        data = timeline([{"T1": v} for v in (6, "", 6, 6, 6)])
        step = {"kind": "condition", "all": [{"sensor": "T1", "above": 5}], "dwell": "2m", "timeout": "1h"}
        self.assertEqual(build_step_map(procedure([step]), data).segments[0].last_row, 4)
        with self.assertRaisesRegex(Refusal, 'never held'):
            build_step_map(procedure([step]), replace(data, rows=data.rows[:4]))

    def test_unmapped_actuator_and_no_matching_row_refused(self):
        data = timeline([{"Pump_1_UserSetPoint": 0}])
        for step in (action(25), {"kind": "action", "actuator": "valve.cv_position", "value": 1}):
            with self.subTest(step=step), self.assertRaises(Refusal):
                build_step_map(procedure([step]), data)

    def test_arctic_cm_encoding_and_pump_band(self):
        for step, value, match in (({"kind": "action", "actuator": "cm.power", "target": {"device_id": 1}, "value": "shutdown"}, "ON", True),
                                    ({"kind": "action", "actuator": "arctic.power", "target": {"device_id": 1}, "value": True}, "On", True),
                                    (action(), 25.5, True), (action(), 25.51, False)):
            expected = expected_write(step)
            self.assertEqual(tap_matches(expected, TapEvent(expected.actuator, expected.target, value, 0, "test")), match)

    def test_running_readback_does_not_prove_the_wrong_operating_command(self):
        expected = expected_write({"kind": "action", "actuator": "pump.operating_mode", "target": {"pump_id": 1}, "value": 1})
        self.assertFalse(tap_matches(expected, TapEvent("pump.operating_mode", {"pump_id": 1}, 3, 0, "bacnet_write")))


class FeedTests(unittest.TestCase):
    TEXT = 'CONTROLLERSYNC\t1\nRUN\trun-a\trunning\nSTEP\t0\taction\nDONE\t-\nSEQ\t9\n---\n1\t1.0\tRUN_START\t-\ttest\t12345678\t60\tcases\tfuture\n3\t2.0\tSTEP_START\t0\taction\n'

    def test_header_sequence_and_extension_preserved(self):
        page = parse_page(self.TEXT)
        self.assertEqual(page.seq, 9)
        self.assertIsNone(page.done)
        self.assertEqual(page.events[0].extra_fields, ("12345678", "60", "cases", "future"))

    def test_current_controller_run_header_with_trailing_metadata(self):
        text = (
            'CONTROLLERSYNC\t1\n'
            'RUN\trun-20261104-114029-a0ba9a\tfinished\t-\n'
            'STEP\t-\t-\nDONE\t0\nSEQ\t21\n---\n'
            '0\t1793810429.277\tRUN_START\t-\tSystem Checkout\t3a7a08a9\t1\t'
            '6560b145af719cc39a2c305b292b4205afb77335aa390c6b32a7729f6fefafe7\n'
            '5\t1793810429.281\tSTEP_START\t0\taction\n'
            '6\t1793810429.281\tACTION_SENT\t0\tpump.setpoint=75\n'
            '7\t1793810438.670\tSTEP_DONE\t0\taction\n'
            '8\t1793810438.670\tRUN_END\t-\tfinished\n'
            '9\t1793810438.676\tTEARDOWN\t-\tstart\n'
            '19\t1793810684.999\tTEARDOWN\t-\tincomplete\n'
        )
        page = parse_page(text)
        self.assertEqual(page.run_id, 'run-20261104-114029-a0ba9a')
        self.assertEqual(page.state, 'finished')
        self.assertEqual((page.done, page.seq), (0, 21))
        self.assertIsNone(page.step)
        self.assertEqual([event.seq for event in page.events], [0, 5, 6, 7, 8, 9, 19])
        self.assertEqual(page.events[0].extra_fields[0], '3a7a08a9')
        self.assertEqual(page.events[-1].extra, 'incomplete')
        # A finished baseline is a previous test; preparing must still wait for
        # a fresh RUN_START instead of joining that old System Checkout run.
        source = procedure([{'kind': 'wait', 'duration': '1m'}])
        data = timeline([{'T1': 20}])
        engine = SyncEngine(Settings())
        engine.load(source, source, data, build_step_map(source, data),
                    {'hash': 'cases', 'passed': True, 'failures': []}, page.run_id, 0)
        engine.page(page, None, 1)
        self.assertEqual(engine.state, 'LOADED')
        self.assertIsNone(engine.run_id)

    def test_run_header_extensions_keep_legacy_identity_and_state(self):
        legacy = parse_page(self.TEXT)
        for metadata in ('-', 'operator stopped', '-\tfuture-metadata'):
            with self.subTest(metadata=metadata):
                extended = self.TEXT.replace('RUN\trun-a\trunning\n',
                                             f'RUN\trun-a\trunning\t{metadata}\n')
                self.assertEqual(parse_page(extended), legacy)

    def test_extended_run_header_still_validates_required_fields(self):
        for header in ('RUN', 'RUN\trun-a', 'RUN\trun-a\tinvalid\t-'):
            with self.subTest(header=header), self.assertRaises(Refusal):
                parse_page(self.TEXT.replace('RUN\trun-a\trunning', header))

    def test_unknown_version_and_malformed_lines_fail(self):
        for text in (self.TEXT.replace('CONTROLLERSYNC\t1', 'CONTROLLERSYNC\t2'), self.TEXT + 'broken\n', self.TEXT.replace('SEQ\t9', 'SEQ\t2')):
            with self.subTest(text=text), self.assertRaises(Refusal):
                parse_page(text)

    def test_http_error_reason_and_unusable_cursor_resets(self):
        # 400 is a malformed `since`, 409 a well-formed one from an older run.
        # Both are unusable; 503 is the log being briefly unreadable, and the
        # cursor is still good.
        for status, resets in ((400, True), (409, True), (503, False)):
            error = HTTPError('http://test', status, 'failed', {}, io.BytesIO(b'ERROR\tlog unavailable'))
            with self.subTest(status=status), patch('src.scheduler.feed.urlopen', side_effect=error), \
                    self.assertRaises(FeedUnavailable) as caught:
                FeedSource(Settings()).poll(12)
            self.assertIn('log unavailable', str(caught.exception))
            self.assertEqual(caught.exception.reset_cursor, resets)

    def test_poll_sends_the_run_its_cursor_belongs_to(self):
        """Without `run`, Controller cannot tell a stale bookmark from a bad one and
        refuses the cursor with 409 on every poll, forever."""
        seen = []

        def capture(request, timeout=None):
            seen.append(request.full_url)
            return io.BytesIO(self.TEXT.encode('utf-8'))

        with patch('src.scheduler.feed.urlopen', side_effect=capture):
            source = FeedSource(Settings())
            source.poll()
            source.poll(104)
            source.poll(104, 'run-20261105-170704-4864d6')
            source.poll(None, 'run/with spaces')
        self.assertTrue(seen[0].endswith('/api/automation/runs/sync'))
        self.assertTrue(seen[1].endswith('?since=104'))
        self.assertTrue(seen[2].endswith('?since=104&run=run-20261105-170704-4864d6'))
        self.assertTrue(seen[3].endswith('?run=run%2Fwith%20spaces'), seen[3])


class EngineTests(unittest.TestCase):
    def make(self, steps=None, readings=None):
        steps = steps or [action(), {"kind": "wait", "duration": "2m"}]
        readings = readings or [{"Pump_1_UserSetPoint": 25, "T1": 6}] * 5
        engine = SyncEngine(Settings())
        test = procedure(steps)
        data = timeline(readings)
        engine.load(test, test, data, build_step_map(test, data), {"hash": "cases", "passed": True, "failures": []}, "old", 0)
        engine.effects.clear()
        return engine

    def arm(self, engine):
        engine.page(FeedPage("run", "running", None, None, 1, (feed_event(1, "RUN_START", fields=("12345678", "1", "cases")),)), "test YAML", 1)

    def page(self, engine, seq, kind, step=None, extra="", state="running", now=2):
        engine.page(FeedPage("run", state, step, None, seq, (feed_event(seq, kind, step, extra),)), None, now)

    def test_fresh_identity_gate_and_midrun_guards(self):
        for fields, done, reason in ((("wrong", "1", "cases"), None, "identity"),
                                     (("12345678", "60", "cases"), None, "factor"),
                                     (("12345678", "1", "other"), None, "gate"),
                                     (("12345678", "1", "cases"), 0, "mid-run"),
                                     ((), None, "requires")):
            engine = self.make()
            engine.page(FeedPage("run", "running", None, done, 1, (feed_event(1, "RUN_START", fields=fields),)), "test YAML", 1)
            self.assertEqual(engine.state, "OUT_OF_SYNC")
            self.assertIn(reason, engine.reason)

    def test_an_opening_note_already_done_does_not_block_arming(self):
        """Observed on the rig: every run refused with "joined mid-run".

        Controller logs STEP_DONE 0 four milliseconds after RUN_START, so a
        one-second poller never sees a generated procedure before its opening
        note is finished. A note holds row zero and proves nothing, so joining
        after one skips no evidence -- and the events are in the page anyway,
        because a run change makes Controller replay from the top.
        """
        engine = self.make([{"kind": "note"}, action(), {"kind": "wait", "duration": "2m"}])
        engine.page(FeedPage("run", "running", 1, 0, 4, (
            feed_event(1, "RUN_START", fields=("12345678", "1", "cases")),
            feed_event(2, "STEP_START", 0, "note"),
            feed_event(3, "STEP_DONE", 0, "note"),
            feed_event(4, "STEP_START", 1, "action"),
        )), "test YAML", 1)
        self.assertNotEqual(engine.state, "OUT_OF_SYNC", engine.reason)
        self.assertIsNone(engine.reason)
        # It walked the notes rather than assuming them, and is live on step 1.
        self.assertEqual(engine.step, 1)
        self.assertTrue(any(entry.get("event") == "JOIN" for entry in engine.recent))

    def test_a_real_step_already_done_is_still_refused(self):
        """The guard still earns its place: an action completed before we were
        watching has evidence we can never produce."""
        engine = self.make([{"kind": "note"}, action(), {"kind": "wait", "duration": "2m"}])
        engine.page(FeedPage("run", "running", 2, 1, 6, (
            feed_event(1, "RUN_START", fields=("12345678", "1", "cases")),
            feed_event(2, "STEP_START", 0, "note"),
            feed_event(3, "STEP_DONE", 0, "note"),
            feed_event(4, "STEP_START", 1, "action"),
            feed_event(5, "STEP_DONE", 1, "action"),
        )), "test YAML", 1)
        self.assertEqual(engine.state, "OUT_OF_SYNC")
        self.assertIn("mid-run", engine.reason)

    def test_stale_run_is_ignored(self):
        engine = self.make()
        engine.page(FeedPage("old", "running", 0, 2, 9, ()), "test YAML", 1)
        self.assertEqual(engine.state, "LOADED")

    def test_skip_of_expected_step_can_arrive_without_step_start(self):
        engine = self.make([{"kind": "wait", "duration": "1m"}, {"kind": "note"}])
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        self.page(engine, 3, "STEP_DONE", 0)
        self.page(engine, 4, "STEP_SKIP", 1, "operator skipped")
        self.assertEqual(engine.step, 2)
        self.assertNotEqual(engine.state, "OUT_OF_SYNC")

    def test_action_needs_actual_tap_and_wrong_device_cannot_pass(self):
        engine = self.make(); self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        self.page(engine, 3, "ACTION_SENT", 0, 'pump.setpoint=25', now=3)
        engine.tap(TapEvent("pump.setpoint", {"pump_id": 2}, 25, 3, "bacnet_write"), 3)
        self.page(engine, 4, "STEP_DONE", 0, now=4)
        engine.tick(7)
        self.assertEqual(engine.state, "OUT_OF_SYNC")
        self.assertIn('wire check failed', engine.reason)

    def test_late_tap_defers_remaining_feed_events_and_advances(self):
        engine = self.make(); self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        engine.page(FeedPage("run", "running", 1, None, 4, (feed_event(3, "STEP_DONE", 0), feed_event(4, "STEP_START", 1))), None, 3)
        self.assertIsNotNone(engine.pending_done)
        engine.tap(TapEvent("pump.setpoint", {"pump_id": 1}, 25, 3.1, "bacnet_write"), 3.1)
        self.assertEqual((engine.step, engine.state, engine.start_seen), (1, "MOVING", True))

    def test_wait_barrier_jump_and_no_tick_burst(self):
        engine = self.make([{"kind": "wait", "duration": "3m"}])
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        engine.tick(600)
        self.assertEqual(engine.row, 1)  # Hundreds of seconds late still plays one row.
        engine.tick(600.01)
        self.assertEqual(engine.row, 1)
        self.page(engine, 3, "STEP_DONE", 0, now=601)
        self.assertEqual(engine.row, 2)
        self.assertTrue(any(e[0] == "log" and e[1]["event"] == "JUMP" for e in engine.effects))

    def test_bus_write_before_polled_step_start_is_consumed_once_in_order(self):
        engine = self.make([{"kind": "wait", "duration": "1m"}, action(), action()])
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        engine.tap(TapEvent("pump.setpoint", {"pump_id": 1}, 25, 2.5, "bacnet_write"), 2.5)
        self.page(engine, 3, "STEP_DONE", 0)
        self.page(engine, 4, "STEP_START", 1)
        self.page(engine, 5, "STEP_DONE", 1)
        self.assertEqual(engine.step, 2)
        self.page(engine, 6, "STEP_START", 2)
        self.page(engine, 7, "STEP_DONE", 2)
        engine.tick(10)
        self.assertEqual(engine.state, "OUT_OF_SYNC")  # One write cannot prove two actions.

    def test_prearm_or_different_run_write_cannot_prove_an_action(self):
        for when in ("prearm", "other-run"):
            engine = self.make()
            if when == "prearm":
                engine.tap(TapEvent("pump.setpoint", {"pump_id": 1}, 25, .5, "bacnet_write"), .5)
            self.arm(engine)
            if when == "other-run":
                engine.tap(TapEvent("pump.setpoint", {"pump_id": 1}, 25, 1.5, "bacnet_write", "other"), 1.5)
            self.page(engine, 2, "STEP_START", 0)
            self.page(engine, 3, "STEP_DONE", 0)
            engine.tick(10)
            self.assertEqual(engine.state, "OUT_OF_SYNC")

    def test_dispatch_and_other_device_receipts_do_not_discard_future_bus_evidence(self):
        backend = {"kind": "action", "actuator": "cm.low_temp.arm", "target": {"session": "dual"}}
        engine = self.make([backend, action(25, 1), action(50, 2)],
                           [{"CM1_Low_Temp_Armed": 1, "Pump_1_UserSetPoint": 25, "Pump_2_UserSetPoint": 50}] * 2)
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        # Independent producers can report pump 2 before pump 1, and both before
        # the polled backend ACTION_SENT line reaches the actor.
        engine.tap(TapEvent("pump.setpoint", {"pump_id": 2}, 50, 2.1, "bacnet_write"), 2.1)
        engine.tap(TapEvent("pump.setpoint", {"pump_id": 1}, 25, 2.2, "bacnet_write"), 2.2)
        self.page(engine, 3, "ACTION_SENT", 0, 'cm.low_temp.arm=null')
        self.page(engine, 4, "STEP_DONE", 0)
        self.page(engine, 5, "STEP_START", 1)
        self.page(engine, 6, "STEP_DONE", 1)
        self.page(engine, 7, "STEP_START", 2)
        self.page(engine, 8, "STEP_DONE", 2)
        self.assertEqual(engine.step, 3)
        self.assertNotEqual(engine.state, "OUT_OF_SYNC")

    def test_hold_reapplies_and_never_crosses_barrier(self):
        engine = self.make([{"kind": "wait", "duration": "2m"}])
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        for now in (62, 122, 182):
            engine.tick(now)
        self.assertEqual((engine.row, engine.state), (1, "HOLDING"))
        self.assertGreaterEqual(sum(1 for kind, row in engine.effects if kind == "row" and row.index == 1), 3)

    def test_run_end_waits_for_header_and_teardown_leak_overrides_finished(self):
        engine = self.make(); self.arm(engine)
        self.page(engine, 2, "RUN_END", extra="finished")
        self.assertEqual(engine.state, "ARMED")
        self.page(engine, 3, "TEARDOWN", extra="start")
        self.assertEqual(engine.state, "TEARDOWN")
        engine.tick(1000)
        self.assertEqual(engine.state, "TEARDOWN")
        engine.page(FeedPage("run", "finished", None, None, 3, ()), None, 1001)
        self.assertEqual(engine.state, "DONE")
        engine.page(FeedPage("run", "leak", None, None, 4, (feed_event(4, "RUN_END", extra="leak"),)), None, 1002)
        self.assertEqual(engine.state, "OUT_OF_SYNC")
        self.assertIn('leak', engine.reason)

    def test_step_order_fail_and_changed_run_freeze(self):
        for kind in ("order", "failure", "new-run"):
            engine = self.make(); self.arm(engine)
            if kind == "order": self.page(engine, 2, "STEP_START", 4)
            elif kind == "failure": self.page(engine, 2, "STEP_FAIL", 0, "confirmation timed out")
            else: engine.page(FeedPage("different", "running", None, None, 2, ()), None, 2)
            self.assertEqual(engine.state, "OUT_OF_SYNC")
            self.assertEqual(engine.row, 0)

    def test_hold_backstop_and_unreachable_recovery(self):
        engine = self.make(); self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        engine.tick(363)
        self.assertIn('silent on step 0', engine.reason)
        engine.health(False, "timeout", 400)
        self.assertTrue(engine.reachable)
        engine.health(False, "timeout", 406)
        self.assertFalse(engine.reachable)
        engine.health(True, None, 407)
        self.assertTrue(engine.reachable)

    def test_backend_and_valve_dispatch_evidence_is_explicit(self):
        step = {"kind": "action", "actuator": "cm.low_temp.arm", "target": {"session": "dual"}}
        engine = self.make([step], [{"CM1_Low_Temp_Armed": 1}])
        self.arm(engine); self.page(engine, 2, "STEP_START", 0)
        self.page(engine, 3, "ACTION_SENT", 0, 'cm.low_temp.arm=null')
        self.page(engine, 4, "STEP_DONE", 0)
        self.assertEqual(engine.step, 1)
        self.assertTrue(any(e["event"] == "DISPATCH_CHECK" for e in engine.recent))


class MockerTests(unittest.TestCase):
    def test_all_supplied_contract_examples_decode_through_stub_transport(self):
        root = Path(__file__).resolve().parents[1] / "src/scheduler/contracts/mocker-examples"
        examples = list(root.glob("*.json"))
        self.assertEqual(len(examples), 10)
        for path in examples:
            for step in json.loads(path.read_text(encoding="utf-8"))["steps"]:
                if "advance_s" in step:
                    continue  # Fake-server clock operation, not an HTTP exchange.
                request, reply = step["request"], step["response"]
                client = MockerClient("http://stub", request.get("role", "emulator"))
                encoded = json.dumps(reply["body"]).encode()
                with self.subTest(example=path.name, route=request["path"]):
                    if reply["status"] == 200:
                        response = Mock(status=200)
                        response.read.return_value = encoded
                        context = Mock()
                        context.__enter__ = Mock(return_value=response)
                        context.__exit__ = Mock(return_value=False)
                        with patch('src.scheduler.mocker_client.urllib.request.urlopen', return_value=context):
                            actual = client.request(request["method"], request["path"], request.get("body"), request.get("query"))
                        self.assertEqual(actual, reply["body"])
                    else:
                        error = HTTPError("http://stub", reply["status"], "contract", {}, io.BytesIO(encoded))
                        with patch('src.scheduler.mocker_client.urllib.request.urlopen', side_effect=error), self.assertRaises(MockerContractError):
                            client.request(request["method"], request["path"], request.get("body"), request.get("query"))

    def test_cursor_uses_last_write_and_boot_gap_fails_closed(self):
        tap = WriteTap("http://test")
        tap.client.request = Mock(side_effect=[
            dict(boot_id="a", next_seq=3, gap=False, writes=[dict(seq=2, delivered=True)]),
            dict(boot_id="b", next_seq=1, gap=True, gap_reason="restart", writes=[]),
        ])
        self.assertFalse(tap.poll().gap)
        self.assertEqual(tap.since, 2)
        self.assertTrue(tap.poll().gap)
        self.assertEqual(tap.since, 0)
        self.assertEqual(tap.client.request.call_args_list[0].kwargs["query"], {"since": 0, "boot_id": None})
        self.assertEqual(tap.client.request.call_args_list[1].kwargs["query"], {"since": 2, "boot_id": "a"})

    def test_rejected_push_and_undelivered_write_are_not_success(self):
        pusher = MeasuredPusher("http://test")
        pusher.client.request = Mock(return_value={"rejected": [{"key": "cm.1.bad", "reason": "ownership"}]})
        with self.assertRaises(MockerRejected):
            pusher.push({"cm.1.bad": 1}, 5, 0)
        tap = WriteTap("http://test")
        tap.client.request = Mock(return_value=dict(boot_id="a", gap=False, writes=[dict(seq=1, delivered=False)]))
        result = tap.poll()
        self.assertFalse(result.entries)
        self.assertEqual(len(result.undelivered), 1)

    def test_value_vocabulary_and_side_effect_exclusion(self):
        for family, point, value, expected in (("arctic", "working_mode", 5, "Hot Water Mode"),
                                               ("arctic", "unit_onoff", 1, "On"),
                                               ("climate_master", "emergency_shutdown", True, "shutdown")):
            self.assertEqual(step_value_for(dict(family=family, point=point, value=value)), expected)
        self.assertIsNone(actuator_for(dict(family="cm_circulation", point="source_pump")))

    def test_measured_whitelist_has_only_twelve_recorded_points(self):
        self.assertEqual(len(PUSH_POINTS), 12)
        self.assertTrue(all(p["class"] == "measured" and p["csv_column"] for p in PUSH_POINTS))
        self.assertEqual(PUMP_MEASUREMENTS["Pressure"][1], 1 / 14.5)
        self.assertEqual(PUMP_MEASUREMENTS["Flow"][1], 1 / 4.4)
        self.assertNotIn("UserSetPoint", PUMP_MEASUREMENTS)
        self.assertNotIn("ActualSetPoint", PUMP_MEASUREMENTS)

    def test_mocker_owns_the_esp32_transport_but_never_the_arctic_registers(self):
        """The Arctic spans two wires; MOCKER_FAMILIES must not hand over both.

        Controller drives the holding registers over real Modbus RTU to this emulator's
        own serial server, and only the ESP32's HTTP surface has no local stand-in.
        """
        both = ("arctic", "climate_master", "cm_circulation")
        self.assertFalse(mocker_owns(both, "arctic", NATIVE))
        self.assertTrue(mocker_owns(both, "arctic", "esp32-http"))
        self.assertFalse(mocker_owns(("climate_master",), "arctic", "esp32-http"))
        # A family with one wire is still all-or-nothing.
        self.assertTrue(mocker_owns(both, "climate_master", NATIVE))
        self.assertTrue(mocker_owns(both, "cm_circulation", NATIVE))
        self.assertFalse(mocker_owns((), "climate_master", NATIVE))
        self.assertEqual(POINT_TRANSPORT[("arctic", "esp32_mode")], "esp32-http")
        self.assertEqual(POINT_TRANSPORT[("arctic", "esp32_rssi")], "esp32-http")
        self.assertEqual(POINT_TRANSPORT[("arctic", "working_mode")], NATIVE)
        self.assertEqual(POINT_TRANSPORT[("climate_master", "mc_switch")], NATIVE)

    def test_arctic_measurements_stay_local_while_arctic_is_a_mocker_family(self):
        """Every pushable Arctic point is a register, so all of them bind locally.

        Routing them to the mocker fed the replay to a transport Controller never read,
        leaving it on the local device's hardcoded defaults for a whole run.
        """
        columns = ("ARC1_Water_Tank_Temp_C", "ARC1_Outlet_Water_Temp_C",
                   "ARC1_Inlet_Water_Temp_C", "ARC1_Outdoor_Ambient_Temp_C")
        config = SimpleNamespace(
            rtd=SimpleNamespace(sensors=[]),
            grundfos=SimpleNamespace(devices=[]),
            arctic_hp=SimpleNamespace(devices=[SimpleNamespace(device_id=1)]))
        timeline = SimpleNamespace(header=columns, rows=())
        bindings, _warnings, errors = output_bindings(
            config, timeline, ("arctic", "climate_master", "cm_circulation"))
        self.assertEqual(errors, [])
        self.assertEqual({b.family for b in bindings}, {"arctic"})
        self.assertEqual({b.column for b in bindings}, set(columns))
        # The register, not the mocker key, is what the local device is driven by.
        self.assertEqual({b.field for b in bindings}, {2100, 2102, 2103, 2110})

    def test_rig_omits_missing_mocked_measurement_and_refuses_missing_local(self):
        from src.scheduler.rig import Binding
        emulator = SimpleNamespace(rtd_manager=Mock(), grundfos_manager=Mock(), arctic_hp_manager=Mock())
        rig = CompositeRigOutput(emulator, Settings())
        rig.pusher.push = Mock()
        rig.configure([Binding("mocker", "arctic", "ARC1_Water_Tank_Temp_C", "arctic.1.water_tank_temp")], 60)
        rig.apply_row(Row(0, 0, "timestamp", {"ARC1_Water_Tank_Temp_C": None}))
        self.assertEqual(rig.pusher.push.call_args.args[0], {})
        rig.configure([Binding("rtd", "T1", "T1", 0)], 60)
        with self.assertRaisesRegex(Refusal, 'unreadable'):
            rig.apply_row(Row(0, 0, "timestamp", {"T1": None}))
        emulator.rtd_manager.apply_temperature_row.assert_not_called()


if __name__ == "__main__":
    unittest.main()
