"""Public startup must require local wiring instead of embedding an installation."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.scheduler import startup


class LocalStartupConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        patcher = patch.object(startup, 'MODE_DIRECTORY', self.directory)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = SimpleNamespace(valves=SimpleNamespace(ball_valves=[]),
                                      grundfos=SimpleNamespace(devices=[]), startup_bindings={})
        self.timeline = SimpleNamespace(header=(), rows=[SimpleNamespace(timestamp=0, values={})])

    def write(self, name, value):
        (self.directory / name).write_text(json.dumps(value), encoding='utf-8')

    def modes(self, config=None):
        for _, filename in startup.MODE_FILES.values():
            self.write(filename, {'modes': [{'mode_name': 'Local baseline', 'baseline': True,
                                            'mode_config': config or {}}]})

    def test_missing_tables_block_preparation_without_a_file_error(self):
        plan = startup.build_startup_plan(self.config, self.timeline, ())
        self.assertEqual(len(plan['errors']), len(startup.MODE_FILES))
        self.assertTrue(all('configure local mode file' in message for message in plan['errors']))
        self.assertEqual(plan['baseline'], {})

    def test_bindings_have_no_public_installation_defaults(self):
        self.assertEqual(startup.default_bindings(), {})
        self.write('startup_bindings.json', {'CM.CV1': 'valve:example'})
        self.assertEqual(startup.default_bindings(), {'CM.CV1': 'valve:example'})

    def test_malformed_bindings_are_a_readable_blocker(self):
        self.write('startup_bindings.json', ['invalid'])
        plan = startup.build_startup_plan(self.config, self.timeline, ())
        self.assertIn('Local startup bindings could not be loaded', plan['errors'][0])

    def test_explicit_baseline_marker_does_not_depend_on_private_names(self):
        self.modes()
        plan = startup.build_startup_plan(self.config, self.timeline, ())
        self.assertFalse(plan['errors'], plan['errors'])
        self.assertEqual(len(plan['baseline_modes']), len(startup.MODE_FILES))

    def test_unmapped_roles_are_blockers_instead_of_silently_skipped(self):
        self.modes({'CV1': 1})
        plan = startup.build_startup_plan(self.config, self.timeline, ())
        self.assertEqual(len(plan['errors']), len(startup.MODE_FILES))
        self.assertTrue(all('configure a local startup binding' in message for message in plan['errors']))


if __name__ == '__main__':
    unittest.main()
