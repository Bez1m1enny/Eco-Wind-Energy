"""Sprawdź uruchamianie i położenie istniejących danych po reorganizacji."""
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from administracja import AdminApp
import historia_pomiarow
import local_broker
import lokalny_model
import telemetry_api
import telemetry_settings

ROOT = Path(__file__).resolve().parent.parent
APPLICATION = ROOT / 'Aplikacja'


class ProjectStructureTests(unittest.TestCase):
    def test_launchers_and_existing_data_paths(self):
        launchers = {'Uruchomienie.bat': 'app.py', 'Administracja.bat': 'administracja.py',
                     'Symulator lokalny.bat': 'symulator_lokalny.py'}
        for launcher, script in launchers.items():
            with self.subTest(launcher=launcher):
                self.assertIn('Aplikacja\\' + script, (ROOT / launcher).read_text(encoding='utf-8'))
                self.assertTrue((APPLICATION / script).is_file())
        self.assertEqual(telemetry_settings.SETTINGS, ROOT / 'ustawienia' / 'serwery.json')
        self.assertEqual(lokalny_model.CONFIG, ROOT / 'ustawienia' / 'symulator_lokalny.json')
        self.assertEqual(lokalny_model.INCIDENTS, ROOT / 'Raporty' / 'Incydenty')
        self.assertEqual(historia_pomiarow.HISTORY_DIR, ROOT / 'Raporty' / 'Historia pomiarów')
        self.assertEqual(telemetry_api.ARCHIVE, ROOT / 'dane_archiwalne' / 'scenariusz_7.json')
        self.assertTrue((local_broker.BIN / 'mosquitto.exe').is_file())
        self.assertEqual({record['device_id'] for record in telemetry_api.load_archived_telemetry()},
                         {'wt_01_node', 'wt_04_node', 'substation_gw'})

    def test_application_modules_import_from_an_unrelated_working_directory(self):
        code = ('import json, sys; sys.path.insert(0, sys.argv[1]); '
                'import app, administracja, symulator_lokalny, project_paths; '
                'print(json.dumps({"root": str(project_paths.PROJECT_ROOT), '
                '"app": app.__file__, "admin": administracja.__file__, '
                '"sim": symulator_lokalny.__file__}))')
        env = os.environ.copy()
        env.pop('PYTHONPATH', None)
        with tempfile.TemporaryDirectory(prefix='eco-other-cwd-') as directory:
            result = subprocess.run([sys.executable, '-c', code, str(APPLICATION)], cwd=directory,
                                    env=env, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = json.loads(result.stdout)
        self.assertEqual(Path(loaded['root']), ROOT)
        for key in ('app', 'admin', 'sim'):
            self.assertEqual(Path(loaded[key]).parent, APPLICATION)

    def test_administration_launches_simulator_from_new_location(self):
        window = SimpleNamespace(sim_status=Mock())
        with patch('administracja.subprocess.Popen') as launch:
            AdminApp.launch_simulator(window)
        command = launch.call_args.args[0]
        self.assertEqual(Path(command[1]), APPLICATION / 'symulator_lokalny.py')
        self.assertEqual(Path(launch.call_args.kwargs['cwd']), ROOT)
        window.sim_status.set.assert_called_once()


if __name__ == '__main__':
    unittest.main()
