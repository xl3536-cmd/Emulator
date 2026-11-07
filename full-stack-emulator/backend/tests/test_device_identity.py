"""Renaming and replay bindings must not change protocol command identity."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config.defaults import build_default_config
from src.config.store import ConfigStore
from src.managers.grundfos_manager import GrundfosManager
from src.managers.sync_scheduling_manager import SyncSchedulingManager
from src.models.grundfos import GrundfosConfig, GrundfosDeviceConfig
from src.scheduler.column_map import expected_write, tap_matches
from src.scheduler.model import Refusal
from src.scheduler.rig import output_bindings, pump_recording_prefixes
from src.scheduler.step_mapper import build_step_map
from src.scheduler.testfile import Procedure
from test_scheduling import timeline
from src.sensors.grundfos.emulator import AdapterGroup


class DeviceIdentityTests(unittest.TestCase):
    def config(self, prefix='Boiler_Loop'):
        config = build_default_config()
        config.rtd.sensors = []
        device = GrundfosDeviceConfig(recording_prefix=prefix)
        device.pump.id = 37
        device.pump.name = 'Any pump name / west plant'
        config.grundfos = GrundfosConfig(devices=[device])
        return config

    def test_engine_label_is_translated_to_controller_id_for_every_write(self):
        config = self.config()
        manager = GrundfosManager(config.grundfos)
        scheduler = SyncSchedulingManager(SimpleNamespace())
        scheduler._thread_tap = Mock()
        manager.write_sink = scheduler._pump_write
        group = AdapterGroup('/dev/test', [config.grundfos.devices[0].model_dump()], on_write=manager._on_write)
        action = {'actuator': 'pump.setpoint', 'target': {'pump_id': 37}, 'value': 25}
        expected = expected_write(action, pump_recording_prefixes(config))
        for name in ('First name', 'A completely different name'):
            config.grundfos.devices[0].pump.name = name
            group._handle_line('DEVICE g37 WRITE {"type":1,"instance":0,"priority":1,"value":25}')
        self.assertIsNone(group.error)
        self.assertEqual(scheduler._thread_tap.call_count, 2)
        for call in scheduler._thread_tap.call_args_list:
            self.assertEqual(call.args[0].target, {'pump_id': 37})
            self.assertTrue(tap_matches(expected, call.args[0]))
        manager._on_write('c37', {'type': 1, 'instance': 0, 'value': 25})
        self.assertEqual(scheduler._thread_tap.call_count, 2)

    def test_custom_prefix_drives_measurements_and_step_mapping_after_rename(self):
        config = self.config()
        data = timeline([{'Boiler_Loop_Flow': 44, 'Boiler_Loop_UserSetPoint': 25}])
        step = {'kind': 'action', 'actuator': 'pump.setpoint', 'target': {'pump_id': 37}, 'value': 25}
        source = Procedure('Example', (step,), '12345678', 1, '', {})
        prefixes = pump_recording_prefixes(config)
        mapping = build_step_map(source, data, pump_prefixes=prefixes)
        bindings, _, errors = output_bindings(config, data, ())
        self.assertFalse(errors)
        self.assertEqual(mapping.segments[0].expect.column, 'Boiler_Loop_UserSetPoint')
        self.assertEqual(bindings[0].device, 37)
        self.assertEqual(bindings[0].column, 'Boiler_Loop_Flow')
        self.assertEqual(bindings[0].field, 'ai_5')
        config.grundfos.devices[0].pump.name = 'Renamed freely'
        self.assertEqual(output_bindings(config, data, ()), (bindings, [], []))

    def test_explicit_prefix_can_reassign_legacy_recording_to_new_card_id(self):
        config = self.config('Pump_1')
        prefixes = pump_recording_prefixes(config)
        self.assertEqual(prefixes[37], 'Pump_1')
        self.assertNotIn(1, prefixes)
        data = timeline([{'Pump_1_Flow': 44}])
        bindings, _, errors = output_bindings(config, data, ())
        self.assertFalse(errors)
        self.assertEqual(bindings[0].device, 37)
        duplicate = config.grundfos.devices[0].model_copy(deep=True)
        duplicate.pump.id = 38
        config.grundfos.devices.append(duplicate)
        with self.assertRaisesRegex(Refusal, 'more than one pump'):
            pump_recording_prefixes(config)

    def test_legacy_presets_still_bind_by_id_regardless_of_name(self):
        config = self.config('')
        config.grundfos.devices[0].pump.id = 1
        self.assertEqual(pump_recording_prefixes(config)[1], 'Pump_1')
        self.assertEqual(expected_write({'actuator': 'pump.setpoint', 'target': {'pump_id': 1}, 'value': 25}).column,
                         'Pump_1_UserSetPoint')

    def test_names_and_recording_prefix_survive_save_load_and_migration(self):
        config = build_default_config()
        config.rtd.sensors[0].name = 'Tank return temperature'
        config.grundfos.devices[0].pump.name = 'Any pump name'
        config.grundfos.devices[0].recording_prefix = 'Any_Prefix'
        config.device_names = {'climate_master:1': 'Basement unit', 'cm_circulation:1': 'Basement pumps'}
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / 'config.json')
            store.save(config)
            saved = store.load()
            self.assertEqual(saved.rtd.sensors[0].name, 'Tank return temperature')
            self.assertEqual(saved.rtd.sensors[0].sensor_name, config.rtd.sensors[0].sensor_name)
            self.assertEqual(saved.grundfos.devices[0].pump.name, 'Any pump name')
            self.assertEqual(saved.grundfos.devices[0].recording_prefix, 'Any_Prefix')
            self.assertEqual(saved.device_names, config.device_names)
            legacy = json.loads(store.config_path.read_text())
            legacy['rtd']['sensors'][0].pop('name')
            legacy.pop('device_names')
            store.config_path.write_text(json.dumps(legacy))
            self.assertEqual(store.load().rtd.sensors[0].name, '')


if __name__ == '__main__':
    unittest.main()
