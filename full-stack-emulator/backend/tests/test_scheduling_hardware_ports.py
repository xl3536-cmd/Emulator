from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.sensors.arctic_hp import emulator as arctic
from src.sensors.grundfos.emulator import AdapterGroup
from src.models.grundfos import GrundfosDeviceConfig


class FakeBlock:
    def __init__(self, address, values):
        self.address, self.values = address, list(values)

    def setValues(self, address, values):
        offset = address - self.address
        if offset < 0 or offset + len(values) > len(self.values):
            return 2
        self.values[offset:offset + len(values)] = values
        return None

    def getValues(self, address, count=1):
        offset = address - self.address
        return self.values[offset:offset + count]


class ArcticTapTests(unittest.TestCase):
    def setUp(self):
        self.block_patch = patch.object(arctic, "ModbusSequentialDataBlock", FakeBlock)
        self.codes_patch = patch.object(arctic, "ExcCodes", SimpleNamespace(ILLEGAL_ADDRESS=2, ILLEGAL_VALUE=3))
        self.block_patch.start(); self.codes_patch.start()
        self.addCleanup(self.block_patch.stop); self.addCleanup(self.codes_patch.stop)
        self.device = arctic.DeviceEmulator(1, 1, "Arctic 1", "left", "")
        self.device.write_sink = Mock()

    def test_bus_writes_including_repeats_are_tapped_but_local_edits_are_not(self):
        self.device.set_display_value(2102, 20)
        self.device.write_sink.assert_not_called()
        for _ in range(2):
            self.assertIsNone(self.device.datablock.setValues(2001, [1]))
        self.assertEqual(self.device.write_sink.call_count, 2)
        self.device.write_sink.assert_called_with(1, 2000, 1)

    def test_readonly_invalid_value_and_crossing_invalid_range_never_emit_evidence(self):
        self.assertEqual(self.device.datablock.setValues(2103, [20]), 2)
        self.assertEqual(self.device.datablock.setValues(2001, [2]), 3)
        self.assertEqual(self.device.datablock.setValues(2000, [1, 1]), 2)
        self.device.write_sink.assert_not_called()
        self.assertEqual(self.device.get_raw(2000), 0)


class GrundfosTapTests(unittest.TestCase):
    def test_actual_write_messages_preserve_repeated_events(self):
        sink = Mock()
        group = AdapterGroup("/dev/test", [GrundfosDeviceConfig().model_dump()], on_write=sink)
        for _ in range(2):
            group._handle_line('DEVICE 1 WRITE {"type":1,"instance":0,"priority":1,"value":25}')
        self.assertEqual(sink.call_count, 2)
        self.assertEqual(sink.call_args.args[0], 1)
        self.assertEqual(sink.call_args.args[1]["value"], 25)
        self.assertIsNone(group.error)

    def test_unknown_pump_write_is_refused(self):
        sink = Mock()
        group = AdapterGroup("/dev/test", [GrundfosDeviceConfig().model_dump()], on_write=sink)
        group._handle_line('DEVICE 99 WRITE {"type":1,"instance":0,"priority":1,"value":25}')
        sink.assert_not_called()
        self.assertIsNotNone(group.error)


if __name__ == "__main__":
    unittest.main()
