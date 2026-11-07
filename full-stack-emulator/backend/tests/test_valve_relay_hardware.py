"""Hardware-free mux, configuration, and retry regression checks."""
import importlib.util
from pathlib import Path
import sys
from threading import Event, Thread, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError
from src.models.valves import I2CMuxConfig, RelayDetectorConfig, ValveConfig, ValveConfigError
from src.sensors.ball_valve import relay_hardware as hardware


class FakeBus:
    def __init__(self):
        self.selected = 0
        self.calls = []
        self.entered = None
        self.release = None

    def write_byte(self, address, value):
        self.selected = value
        self.calls.append(("mux", address, value))

    def write_byte_data(self, address, register, value):
        assert self.selected == 1, "Detector initialization used the feedback channel"
        self.calls.append(("init", address, register, value))

    def read_byte_data(self, address, register):
        assert self.selected == 1, "Detector read used the feedback channel"
        self.calls.append(("read", address, register))
        if self.entered is not None:
            self.entered.set()
            if not self.release.wait(2):
                raise TimeoutError("Test did not release detector read")
        return 1 if register == hardware.GPIOA else 2

    def close(self):
        pass


class RelayHardwareTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeBus()
        self.bus_factory = patch.object(hardware, "SMBus", return_value=self.bus).start()
        self.board = Mock()

        def set_relay(channel, state):
            self.assertEqual(self.bus.selected, 2)
            self.bus.calls.append(("relay", channel, state))
        self.board.set.side_effect = set_relay
        self.driver = patch.object(hardware, "SM16relind").start()

        def create_board(**kwargs):
            self.assertEqual(self.bus.selected, 2)
            return self.board
        self.driver.SM16relind.side_effect = create_board
        self.addCleanup(patch.stopall)
        self.detector = RelayDetectorConfig(i2c_address=0x20)
        self.adapter = hardware.BallValveRelayHardwareAdapter(
            [self.detector], i2c_mux=I2CMuxConfig(enabled=True),
        )

    def test_manager_polls_all_boards_without_any_valves(self):
        from src.managers.valve_manager import ValveManager
        detectors = [RelayDetectorConfig(i2c_address=address) for address in range(0x20, 0x26)]
        self.adapter.apply_config(detectors, 1, I2CMuxConfig(enabled=True))
        manager = ValveManager.__new__(ValveManager)
        manager.lock = RLock()
        manager.relay_hardware = self.adapter
        manager.config_by_id = {}
        manager.states = {}
        manager.tick()
        states = self.adapter.snapshot_detectors()
        self.assertEqual(len(states), 6)
        self.assertTrue(all(state.available and state.last_word == 0x0201 for state in states))
        self.assertEqual(len([call for call in self.bus.calls if call[0] == "read"]), 12)

    def test_poll_failure_isolated_and_recovers_on_next_cycle(self):
        detectors = [RelayDetectorConfig(i2c_address=0x20),
                     RelayDetectorConfig(i2c_address=0x21),
                     RelayDetectorConfig(i2c_address=0x22, enabled=False)]
        self.adapter.apply_config(detectors, 1, I2CMuxConfig(enabled=True))
        original = self.bus.read_byte_data
        def fail_one(address, register):
            if address == 0x20:
                raise OSError("board disconnected")
            return original(address, register)
        self.bus.read_byte_data = fail_one
        self.adapter.poll_detectors()
        states = {state.i2c_address: state for state in self.adapter.snapshot_detectors()}
        self.assertFalse(states[0x20].available)
        self.assertTrue(states[0x21].available)
        self.assertEqual(states[0x22].error, "Detector disabled")
        self.assertFalse(any(call[0] in ("init", "read") and call[1] == 0x22 for call in self.bus.calls))
        self.bus.read_byte_data = original
        self.adapter.poll_detectors()
        self.assertTrue(self.adapter.has_detector(0x20))

    def test_valves_share_one_polled_sample_without_extra_i2c_reads(self):
        self.adapter.poll_detectors()
        self.bus.calls.clear()
        self.assertTrue(self.adapter.read_detector_channel(0x20, 1, refresh=False))
        self.assertFalse(self.adapter.read_detector_channel(0x20, 2, refresh=False))
        self.assertEqual(self.bus.calls, [])

    def test_alternating_reads_and_cached_relay_writes_select_each_time(self):
        self.assertTrue(self.adapter.read_detector_channel(0x20, 1))
        self.assertTrue(self.adapter.write_feedback_relay(0, 1, True))
        self.assertFalse(self.adapter.read_detector_channel(0x20, 2))
        self.assertTrue(self.adapter.write_feedback_relay(0, 1, False))
        self.assertEqual([call[2] for call in self.bus.calls if call[0] == "mux"], [1, 2, 1, 2])
        self.assertEqual(len([call for call in self.bus.calls if call[0] == "init"]), 4)
        self.driver.SM16relind.assert_called_once()
        self.assertEqual(self.adapter.snapshot_detectors()[0].last_word, 0x0201)

    def test_failed_mux_selection_never_accesses_downstream_devices(self):
        self.bus.write_byte = Mock(side_effect=OSError("mux unavailable"))
        self.assertIsNone(self.adapter.read_detector_channel(0x20, 1))
        self.assertFalse(self.adapter.write_feedback_relay(0, 1, True))
        self.assertEqual(self.bus.calls, [])
        self.driver.SM16relind.assert_not_called()
        self.assertIn("mux", self.adapter.get_detector_error(0x20))
        self.assertFalse(self.adapter.snapshot_detectors()[0].available)

    def test_open_bus_failure_is_reported_without_raising(self):
        self.bus_factory.side_effect = OSError("bus missing")
        self.assertIsNone(self.adapter.read_detector_channel(0x20, 1))
        self.assertFalse(self.adapter.write_feedback_relay(0, 1, True))
        self.assertIn("bus missing", self.adapter.get_detector_error(0x20))

    def test_failed_read_clears_stale_word_and_reinitializes_on_recovery(self):
        self.adapter.read_detector_channel(0x20, 1)
        original = self.bus.read_byte_data
        self.bus.read_byte_data = Mock(side_effect=OSError("read failed"))
        self.assertIsNone(self.adapter.read_detector_channel(0x20, 1))
        self.assertIsNone(self.adapter.snapshot_detectors()[0].last_word)
        self.bus.read_byte_data = original
        self.assertTrue(self.adapter.read_detector_channel(0x20, 1))
        self.assertEqual(len([call for call in self.bus.calls if call[0] == "init"]), 8)

    def test_hot_config_reapplies_pullups_bus_and_enable_changes(self):
        self.adapter.read_detector_channel(0x20, 1)
        changed = self.detector.model_copy(update={"i2c_bus": 2, "use_internal_pullups": True})
        self.adapter.apply_config([changed], 1, I2CMuxConfig(enabled=True))
        self.assertTrue(self.adapter.read_detector_channel(0x20, 1))
        self.bus_factory.assert_called_with(2)
        self.assertIn(("init", 0x20, hardware.GPPUA, 0xFF), self.bus.calls)
        self.adapter.apply_config([changed.model_copy(update={"enabled": False})], 1, I2CMuxConfig(enabled=True))
        self.bus.calls.clear()
        self.assertIsNone(self.adapter.read_detector_channel(0x20, 1))
        self.assertEqual(self.bus.calls, [])
        self.assertEqual(self.adapter.get_detector_error(0x20), "Detector disabled")

    def test_direct_feedback_does_not_require_smbus_or_touch_mux(self):
        with patch.object(hardware, "SMBus", None):
            self.driver.SM16relind.side_effect = None
            self.driver.SM16relind.return_value = self.board
            self.board.set.side_effect = None
            adapter = hardware.BallValveRelayHardwareAdapter()
            self.assertTrue(adapter.write_feedback_relay(0, 1, True))
        self.assertEqual(self.bus.calls, [])

    def test_concurrent_feedback_cannot_switch_mux_mid_detector_read(self):
        self.bus.entered, self.bus.release = Event(), Event()
        attempted, completed = Event(), Event()
        detector = Thread(target=self.adapter.read_detector_channel, args=(0x20, 1))
        def feedback():
            attempted.set()
            self.adapter.write_feedback_relay(0, 1, True)
            completed.set()
        relay = Thread(target=feedback)
        detector.start()
        try:
            self.assertTrue(self.bus.entered.wait(2))
            relay.start()
            self.assertTrue(attempted.wait(2))
            self.assertFalse(completed.wait(0.05))
            self.assertEqual(self.bus.selected, 1)
        finally:
            self.bus.release.set()
            detector.join(2)
            if relay.ident is not None:
                relay.join(2)
        self.assertTrue(completed.is_set())
        self.assertEqual([call[2] for call in self.bus.calls if call[0] == "mux"], [1, 2])


class ValveConfigurationTests(unittest.TestCase):
    def test_legacy_config_defaults_to_direct_wiring(self):
        self.assertFalse(ValveConfig(ball_valves=[]).i2c_mux.enabled)

    def test_invalid_mux_channels(self):
        for values in ({"detector_channel": 8}, {"feedback_channel": -1},
                       {"detector_channel": 1, "feedback_channel": 1}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                I2CMuxConfig(enabled=True, **values)

    def test_duplicate_boards_report_assignment_error(self):
        config = ValveConfig(ball_valves=[], relay_detectors=[
            RelayDetectorConfig(i2c_address=0x20), RelayDetectorConfig(i2c_address=0x20),
        ])
        with self.assertRaisesRegex(ValveConfigError, "configured more than once"):
            config.validate_runtime_constraints()

    def test_mux_config_roundtrip_preserves_explicit_hardware_settings(self):
        config = ValveConfig(
            ball_valves=[], i2c_mux=I2CMuxConfig(enabled=True),
            relay_detectors=[RelayDetectorConfig(i2c_address=address, enabled=address != 0x20)
                             for address in range(0x20, 0x26)],
        )
        config.validate_runtime_constraints()
        self.assertEqual(ValveConfig.model_validate_json(config.model_dump_json()), config)
        self.assertFalse(config.relay_detectors[0].enabled)

    def test_generator_preserves_hardware_settings(self):
        path = Path(__file__).resolve().parents[1] / "tools/build_config_from_excel.py"
        spec = importlib.util.spec_from_file_location("valve_generator_test", path)
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        record = dict(detector_group=0, detector_channel=1, unique_id="Test", number=1,
                      tag="CV1", adin_stack=0, adin_channel=1, adout_stack=0, adout_channel=1)
        previous = {
            "i2c_mux": {"enabled": True, "detector_channel": 3, "feedback_channel": 4},
            "relay_output_i2c_bus": 2,
            "relay_detectors": [{"i2c_address": 0x20, "i2c_bus": 2, "enabled": False,
                                 "active_low": True, "use_internal_pullups": True}],
        }
        generated = generator.build_valves([record], [], previous)
        self.assertEqual(generated["i2c_mux"]["detector_channel"], 3)
        self.assertEqual(generated["relay_detectors"][0], previous["relay_detectors"][0])
        self.assertEqual(generated["relay_output_i2c_bus"], 2)


class RelayWriteRetryTests(unittest.TestCase):
    def test_failed_feedback_write_is_retried_and_not_reported_as_on(self):
        from src.managers.valve_manager import ValveManager
        from src.models.valves import OVBallValveConfig
        valve = OVBallValveConfig(
            id="OV1", name="Test",
            open_detector={"i2c_address": 0x20, "channel": 1},
            close_detector={"i2c_address": 0x20, "channel": 2},
            open_feedback={"stack": 0, "channel": 1},
            close_feedback={"stack": 0, "channel": 2},
        )
        manager = ValveManager.__new__(ValveManager)
        manager.lock = RLock()
        manager.relay_hardware = Mock()
        manager.relay_hardware.read_detector_channel.return_value = False
        manager.relay_hardware.write_feedback_relay.side_effect = [False, False, True, True]
        manager.states = {valve.id: manager._build_ov_state({}, valve)}
        manager._tick_ov_valve(valve, manager.states[valve.id], 1.0)
        self.assertIsNone(manager.states[valve.id]["last_open_feedback_written"])
        self.assertFalse(manager.states[valve.id]["open_feedback_output_on"])
        manager._tick_ov_valve(valve, manager.states[valve.id], 2.0)
        self.assertEqual(manager.relay_hardware.write_feedback_relay.call_count, 4)
        self.assertTrue(manager.states[valve.id]["last_open_feedback_written"])
        self.assertTrue(manager.states[valve.id]["open_feedback_output_on"])


class ConfigRouteTests(unittest.TestCase):
    def test_assignment_conflict_returns_422_with_readable_detail(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from src.config.defaults import build_default_config

        controller = Mock()
        controller.update_config.side_effect = ValveConfigError("CV1 duplicates OV2 on detector addr 0x20 channel 3")
        path = Path(__file__).resolve().parents[1] / "src/routes/config_routes.py"
        spec = importlib.util.spec_from_file_location("config_route_test", path)
        routes = importlib.util.module_from_spec(spec)
        # Avoid importing the application's hardware-owning manager singleton.
        with patch.dict(sys.modules, {
            "src.controllers.config_controller": SimpleNamespace(config_controller=controller),
        }):
            spec.loader.exec_module(routes)
        app = FastAPI()
        app.include_router(routes.router)
        response = TestClient(app).put("/api/config", json=build_default_config().model_dump(mode="json"))
        self.assertEqual(response.status_code, 422)
        self.assertIn("CV1 duplicates OV2", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
