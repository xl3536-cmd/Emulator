"""Output estimates, per-sensor ownership and saved-config migration; no hardware."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config.defaults import build_default_config
from src.config.store import ConfigStore
from src.models.rtd import RTDConfig, RTDSensorConfig
from src.sensors.rtd.frame_utils import active_equation, code_to_resistance, temperature_to_code
from src.sensors.rtd.sensor import RTDEmulatorSensor


class RTDOverviewTests(unittest.TestCase):
    def setUp(self):
        # Force the transport into memory-only mode even when run on a Pi.
        self.transport = patch.multiple('src.sensors.rtd.chain_driver', spidev=None, GPIO=None)
        self.transport.start()
        self.addCleanup(self.transport.stop)
        self.config = RTDConfig(board_count=2, invert_bits=True, reverse_byte_order=True, sensors=[
            RTDSensorConfig(sensor_name='T1', board_index=0, position=2),
            RTDSensorConfig(sensor_name='T2', board_index=1, position=1, bit_width=8, output_temp_c=20),
        ])
        self.sensor = RTDEmulatorSensor(self.config)
        self.addCleanup(self.sensor.close)

    def test_estimates_follow_logical_code_and_wire_bytes_follow_position_and_inversion(self):
        self.sensor.set_board_bits(0, [1, 0, 1, 0, 0])
        snapshot = self.sensor.snapshot()
        t1 = snapshot.sensors[0]
        self.assertEqual(t1.code, 5)
        self.assertEqual(t1.wire_code, 5 ^ 0x1f)
        self.assertEqual(t1.resistance_ohms, code_to_resistance(self.config.sensors[0], 5))
        a, b = active_equation(self.config.sensors[0])
        self.assertAlmostEqual(t1.estimated_temperature_c, a * t1.resistance_ohms + b)
        self.assertEqual(snapshot.frame_bytes, [t1.wire_code, snapshot.sensors[1].wire_code])
        self.assertFalse(snapshot.hardware_available)
        self.assertNotIn('playback', snapshot.model_dump())

    def test_scheduling_retains_excluded_board_and_reports_each_sensor_source(self):
        before = self.sensor.snapshot().sensors[1]
        self.sensor.apply_temperature_row({'T1': 0})
        snapshot = self.sensor.snapshot()
        self.assertEqual(snapshot.output_source, 'schedule')
        self.assertEqual(snapshot.sensors[0].output_source, 'schedule')
        self.assertEqual(snapshot.sensors[0].code, temperature_to_code(self.config.sensors[0], 0))
        self.assertEqual(snapshot.sensors[1], before)
        self.assertEqual(snapshot.sensors[1].output_source, 'override')

    def test_manual_bits_release_only_the_edited_board_override(self):
        self.sensor.set_board_bits(1, [0] * 8)
        self.assertEqual(self.sensor.snapshot().sensors[1].output_source, 'manual')
        self.assertEqual(self.sensor.snapshot().sensors[1].code, 0)

    def test_sensor_layout_cannot_exceed_the_chain_driver_capacity(self):
        for board, position in ((200, 1), (0, 201)):
            with self.assertRaises(ValidationError):
                RTDSensorConfig(sensor_name='outside-chain', board_index=board, position=position)

    def test_config_migration_removes_retired_timing_without_changing_device_configuration(self):
        original = build_default_config().model_dump(mode='json')
        old = copy.deepcopy(original)
        old['rtd']['playback'] = {'fast_interval_ms': 1, 'slow_interval_seconds': 60, 'loop': True}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            path.write_text(json.dumps(old), encoding='utf8')
            loaded = ConfigStore(path).load()
            self.assertEqual(loaded.model_dump(mode='json'), original)
            self.assertEqual(json.loads(path.read_text()), original)


if __name__ == '__main__':
    unittest.main()
