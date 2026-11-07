"""Actor lifecycle, output ownership and protocol adapters, with fake ports only."""
import asyncio
from dataclasses import asdict
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.managers.sync_scheduling_manager import SyncSchedulingManager
from src.scheduler.config import Settings
from src.scheduler.feed import FeedUnavailable
from src.scheduler.engine import SyncEngine
from src.scheduler.model import FeedEvent, FeedPage, Refusal
from src.scheduler.rig import CompositeRigOutput
from test_scheduling import procedure, timeline
from src.scheduler.step_mapper import build_step_map


class RigReadinessTests(unittest.TestCase):
    def test_idle_mocker_run_object_is_ready_and_active_run_refused(self):
        rig = CompositeRigOutput(SimpleNamespace(grundfos_manager=Mock()), Settings())
        rig.emulator.grundfos_manager.snapshot.return_value = {"devices": []}
        rig.mocker.check_ready = Mock(return_value={"contract": 1, "families": list(Settings().mocker_families), "run": {"run_id": None}})
        self.assertTrue(rig.check_ready())
        rig.mocker.check_ready.return_value["run"]["run_id"] = "old-run"
        with self.assertRaisesRegex(Refusal, 'old-run'):
            rig.check_ready()


class ActorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        sensor = SimpleNamespace(driver=SimpleNamespace(board_bits=[[1, 0, 1]], set_board_bits=Mock()), output_source="manual", _push_current_frame=Mock())
        self.emulator = SimpleNamespace(config=None,
                                        rtd_manager=SimpleNamespace(sensor=sensor), grundfos_manager=Mock(), arctic_hp_manager=Mock())
        self.manager = SyncSchedulingManager(self.emulator, Settings(log_dir=Path(self.temp.name), mocker_families=(), feed_poll_s=100))
        self.manager.rig = SimpleNamespace(configure=Mock(), check_ready=Mock(), apply_baseline=Mock(), apply_row=Mock(), release=Mock(),
                                           uses_mocker=False, start_run=Mock(), end_run=Mock(),
                                           last_values={}, bindings=(), run_id=None, factor=1)
        self.idle = FeedPage("old", "finished", None, None, 0, ())
        self.manager.feed = SimpleNamespace(poll=Mock(return_value=self.idle), procedure=Mock(return_value="test YAML"))
        source = procedure([{"kind": "wait", "duration": "2m"}])
        data = timeline([{"T1": 10}] * 3)
        mapping = build_step_map(source, data)
        gate = {"hash": "cases", "passed": True, "failures": []}
        report = {"blockers": [], "step_map": [asdict(s) for s in mapping.segments]}
        self.manager.build = Mock(return_value=(source, source, data, mapping, gate, (), report))
        await self.manager.start()

    async def asyncTearDown(self):
        await self.manager.close()
        self.temp.cleanup()

    async def test_prepare_owns_outputs_and_clear_restores_original_bits(self):
        self.emulator.rtd_manager.sensor.sensor_sources = {0: 'override'}
        status = await self.manager.command("prepare", {})
        self.assertEqual(status["state"], "LOADED")
        self.assertTrue(self.manager.owns_outputs)
        with self.assertRaises(Refusal): self.manager.require_manual_access()
        self.manager.rig.apply_row.assert_called_once()
        self.emulator.rtd_manager.sensor.sensor_sources[0] = 'schedule'
        status = await self.manager.command("clear")
        self.assertEqual(status["state"], "IDLE")
        self.assertFalse(self.manager.owns_outputs)
        self.emulator.rtd_manager.sensor.driver.set_board_bits.assert_called_with(0, [1, 0, 1])
        self.assertEqual(self.emulator.rtd_manager.sensor.sensor_sources, {0: 'override'})

    async def test_output_freshness_is_published_only_after_success_and_reset_on_clear(self):
        self.assertIsNone(self.manager.snapshot()['applied_at'])
        status = await self.manager.command('prepare', {})
        self.assertTrue(status['owns_outputs'])
        self.assertIsNotNone(status['applied_at'])
        self.assertGreaterEqual(status['output_age_s'], 0)
        status = await self.manager.command('clear')
        self.assertFalse(status['owns_outputs'])
        self.assertIsNone(status['applied_at'])
        self.assertIsNone(status['output_age_s'])

    async def test_output_failure_freezes_and_reports_last_complete_row(self):
        self.manager.rig.apply_row.side_effect = RuntimeError("SPI write failed")
        with self.assertRaisesRegex(Refusal, 'SPI write failed'):
            await self.manager.command("prepare", {})
        self.assertEqual(self.manager.snapshot()["state"], "OUT_OF_SYNC")
        self.assertEqual(self.manager.snapshot()["row"], -1)
        self.assertTrue(self.manager.snapshot()["output_failed"])
        self.assertIsNone(self.manager.snapshot()['applied_at'])

    async def test_clear_refused_until_controller_stops_and_terminal_header_does_not_erase_failure(self):
        await self.manager.command("prepare", {})
        # Deliver lifecycle pages explicitly; do not race a late idle poll result.
        poller = next(task for task in self.manager.producers if task.get_name() == 'controller-sync-feed')
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)
        await self.manager.queue.join()
        start = FeedEvent(1, 0, "RUN_START", None, "test", ("12345678", "1", "cases"))
        await self.manager.queue.put(("page", (FeedPage("run", "running", None, None, 1, (start,)), "test YAML")))
        await self.manager.queue.join()
        await self.manager.command("stop")
        with self.assertRaisesRegex(Refusal, 'stop Controller'):
            await self.manager.command("clear")
        await self.manager.queue.put(("page", (FeedPage("run", "finished", None, None, 1, ()), None)))
        await self.manager.queue.join()
        self.assertEqual(self.manager.snapshot()["state"], "OUT_OF_SYNC")
        await self.manager.command("clear")
        self.assertEqual(self.manager.snapshot()["state"], "IDLE")

    async def _drive_poll_loop(self, poll):
        """Run _poll_feed until `poll` cancels it. Queue is unread; 4096 is ample."""
        self.manager.feed.poll = Mock(side_effect=poll)
        task = asyncio.create_task(self.manager._poll_feed())
        with patch('src.managers.sync_scheduling_manager.asyncio.sleep', new=AsyncMock()):
            await asyncio.gather(task, return_exceptions=True)
        return [call.args for call in self.manager.feed.poll.call_args_list]

    async def test_a_cursor_from_an_older_run_does_not_wedge_the_poll_loop(self):
        """Observed on the rig: the emulator held since=104 from a finished run,
        Controller started a shorter one, and every poll 409'd. The cursor was reset
        only on 400, so the loop never saw the new run and sat in LOADED while
        Controller ran 28 steps."""
        seen = []

        def poll(since=None, run=None):
            seen.append((since, run))
            if len(seen) > 6:
                raise asyncio.CancelledError
            if since is not None:
                raise FeedUnavailable(
                    'HTTP 409 ERROR\tsince 104 is past the newest line (91) of run run-new; '
                    'send run= and reset since when the run changes', reset_cursor=True)
            return FeedPage('run-new', 'running', None, None, 3, ())

        await self._drive_poll_loop(poll)
        refused = seen.index((3, 'run-new'))
        # The call after a refusal drops the cursor AND its bookmark, instead of
        # resending the pair Controller just rejected. Before the fix this stayed
        # (3, 'run-new') on every subsequent poll, forever.
        self.assertEqual(seen[refused + 1], (None, None))

    async def test_the_run_bookmark_travels_with_the_cursor(self):
        """Without `run`, Controller cannot tell a stale bookmark from a bad one."""
        seen = []

        def poll(since=None, run=None):
            seen.append((since, run))
            if len(seen) > 3:
                raise asyncio.CancelledError
            return FeedPage('run-a', 'running', None, None, 7, ())

        await self._drive_poll_loop(poll)
        self.assertEqual(seen[0], (None, None))
        self.assertIn((7, 'run-a'), seen)

    async def test_initializing_outputs_reports_preparing_instead_of_ready(self):
        entered, release = threading.Event(), threading.Event()
        def initialize(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release initializer')
        self.manager.rig.apply_baseline.side_effect = initialize
        pending = asyncio.create_task(self.manager.command('prepare', {}))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            state = self.manager.snapshot()
            self.assertEqual(state['state'], 'PREPARING')
            self.assertEqual(state['applied_row'], -1)
            self.assertTrue(state['owns_outputs'])
        finally:
            release.set()
        self.assertEqual((await pending)['state'], 'LOADED')

    async def test_running_controller_is_refused_before_any_startup_outputs(self):
        self.manager.feed.poll.return_value = FeedPage('active', 'running', 0, None, 2, ())
        with self.assertRaisesRegex(Refusal, 'already running'):
            await self.manager.command('prepare', {})
        self.manager.rig.apply_baseline.assert_not_called()
        self.manager.rig.apply_row.assert_not_called()

    async def test_startup_failure_never_reports_a_ready_or_applied_row(self):
        self.manager.rig.apply_baseline.side_effect = RuntimeError('relay write failed')
        with self.assertRaisesRegex(Refusal, 'baseline initialization failed.*relay write failed'):
            await self.manager.command('prepare', {})
        state = self.manager.snapshot()
        self.assertEqual(state['state'], 'OUT_OF_SYNC')
        self.assertEqual(state['applied_row'], -1)
        self.assertTrue(state['output_failed'])
        self.manager.rig.apply_row.assert_not_called()
        await self.manager.command('clear')
        self.manager.rig.release.assert_called_once()

    async def test_startup_precedes_row_zero_and_creates_no_controller_taps(self):
        calls = []
        self.manager.feed.poll.side_effect = lambda *args: (calls.append('baseline') or self.idle)
        self.manager.rig.apply_baseline.side_effect = lambda *args: calls.append('startup')
        self.manager.rig.apply_row.side_effect = lambda *args: calls.append('row')
        status = await self.manager.command('prepare', {})
        self.assertEqual(status['state'], 'LOADED')
        self.assertLess(calls.index('baseline'), calls.index('startup'))
        self.assertLess(calls.index('startup'), calls.index('row'))
        self.assertFalse(any(e['event'] == 'TAP' for e in status['recent']))

    async def test_callback_maps_actual_pump_writes_only(self):
        await self.manager.command("prepare", {})
        self.manager._pump_write(1, {"type": 1, "instance": 0, "value": 25})
        self.manager._pump_write(1, {"type": 1, "instance": 0, "value": None})
        await asyncio.sleep(0)
        await self.manager.queue.join()
        taps = [e for e in self.manager.snapshot()["recent"] if e["event"] == "TAP"]
        self.assertEqual(len(taps), 1)
        self.assertEqual(taps[0]["detail"]["actuator"], "pump.setpoint")


if __name__ == "__main__":
    unittest.main()
