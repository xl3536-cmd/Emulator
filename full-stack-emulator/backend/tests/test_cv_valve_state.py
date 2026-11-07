"""Hardware-free checks that CV feedback stays on the wire and CVs start closed."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.managers import valve_manager as manager_module
from src.models.valves import CVValveBehaviorConfig, ValveConfig
from src.sensors.ball_valve.cv.sensor import update_cv_state


def cv_config(valve_id="CV1"):
    return ValveConfig.model_validate(
        {
            "ball_valves": [
                {
                    "id": valve_id,
                    "name": "PCMHCV1",
                    "profile_type": "cv",
                    "relay_detector": {"i2c_address": 0x21, "channel": 3},
                    "input_channel": {"stack": 0, "channel": 1},
                    "output_channel": {"stack": 0, "channel": 1},
                }
            ]
        }
    )


class UpdateCvStateTests(unittest.TestCase):
    def setUp(self):
        self.behavior = CVValveBehaviorConfig(ramp_seconds=8.0)

    def test_detector_off_holds_tracked_position(self):
        state = {"tracked_vout": 5.19}
        update_cv_state(state, self.behavior, vin=0.0, detector_on=False, now=0.0)
        self.assertEqual(state["mode"], "DETECTOR_OFF")
        self.assertAlmostEqual(state["current_vout"], 5.19)

    def test_detector_off_with_no_history_reads_closed(self):
        state = {}
        update_cv_state(state, self.behavior, vin=0.0, detector_on=False, now=0.0)
        self.assertAlmostEqual(state["current_vout"], self.behavior.v_min)

    def test_power_cut_mid_ramp_freezes_position(self):
        state = {"tracked_vout": 2.0}
        update_cv_state(state, self.behavior, vin=6.0, detector_on=True, now=0.0)
        update_cv_state(state, self.behavior, vin=6.0, detector_on=True, now=2.0)
        moved = state["current_vout"]
        self.assertGreater(moved, 2.0)
        self.assertLess(moved, 6.0)
        update_cv_state(state, self.behavior, vin=6.0, detector_on=False, now=3.0)
        self.assertAlmostEqual(state["current_vout"], moved)

    def test_power_restored_resumes_toward_command(self):
        state = {"tracked_vout": 3.0}
        update_cv_state(state, self.behavior, vin=6.0, detector_on=False, now=0.0)
        update_cv_state(state, self.behavior, vin=6.0, detector_on=True, now=1.0)
        update_cv_state(state, self.behavior, vin=6.0, detector_on=True, now=100.0)
        self.assertAlmostEqual(state["current_vout"], 6.0)


class ValveManagerStartupTests(unittest.TestCase):
    def setUp(self):
        self.analog = Mock()
        self.analog.read_input.return_value = 0.0
        self.relay = Mock()
        self.relay.read_detector_channel.return_value = 0
        patch.object(manager_module, "BallValveHardwareAdapter", return_value=self.analog).start()
        patch.object(manager_module, "BallValveRelayHardwareAdapter", return_value=self.relay).start()
        self.addCleanup(patch.stopall)

    def test_startup_ignores_persisted_position(self):
        persisted = {"cv_valves": {"CV1": {"tracked_vout": 7.5, "current_vout": 7.5}}}
        valves = manager_module.ValveManager(cv_config(), persisted_state=persisted)
        self.assertAlmostEqual(valves.states["CV1"]["tracked_vout"], 2.0)
        self.assertAlmostEqual(valves.states["CV1"]["current_vout"], 2.0)

    def test_first_tick_writes_closed_voltage_while_unpowered(self):
        valves = manager_module.ValveManager(cv_config())
        valves.tick()
        self.analog.write_output.assert_called_once_with(0, 1, 2.0)

    def test_config_refresh_keeps_live_position(self):
        valves = manager_module.ValveManager(cv_config())
        valves.states["CV1"]["tracked_vout"] = 6.0
        valves.apply_config(cv_config())
        self.assertAlmostEqual(valves.states["CV1"]["tracked_vout"], 6.0)


if __name__ == "__main__":
    unittest.main()
