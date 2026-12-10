"""Niezależne scenariusze i równoczesne anomalie lokalnego symulatora."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import lokalny_model as local
from devices import DEVICE_ORDER, TURBINES
from administracja import AdminApp
from ml_detector import HybridTelemetryAnalyzer
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from symulator_lokalny import LocalSimulatorApp


class MultipleAnomaliesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='eco-many-scenarios-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_patch = patch.object(local, 'CONFIG', self.root / 'config.json')
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.clock = [25.0]
        self.start = datetime(2026, 12, 6, tzinfo=timezone.utc)
        self.model = local.LocalTelemetryModel(clock=lambda: self.clock[0],
                                               utcnow=lambda: self.start + timedelta(seconds=self.clock[0]))
        self.model.started = 0

    def snapshot(self):
        payload = self.model.snapshot()
        return payload, {record['device_id']: record for record in payload['data']}

    def test_legacy_config_migrates_and_each_device_can_be_reset_independently(self):
        local.CONFIG.write_text(json.dumps({'scenario': 'gearbox_overheat', 'device_id': 'wt_01_node'}), encoding='utf-8')
        self.assertEqual(local.load_config()['scenarios'], {'wt_01_node': 'gearbox_overheat'})
        local.save_config('grid_disconnect', 'wt_04_node')
        local.save_config('communication_failure', 'substation_gw')
        self.assertEqual(local.load_config()['scenarios'], {'wt_01_node': 'gearbox_overheat',
                         'wt_04_node': 'grid_disconnect', 'substation_gw': 'communication_failure'})
        local.save_config('normal', 'wt_04_node')
        self.assertEqual(local.load_config()['scenarios'], {'wt_01_node': 'gearbox_overheat',
                         'substation_gw': 'communication_failure'})
        local.reset_config()
        self.assertEqual(local.load_config(), local.DEFAULT)

    def test_two_turbines_and_station_combine_without_fabricated_labels(self):
        _, baseline = self.snapshot()
        local.save_config('gearbox_overheat', 'wt_01_node')
        local.save_config('grid_disconnect', 'wt_04_node')
        local.save_config('telemetry_spoof', 'substation_gw')
        payload, current = self.snapshot()
        self.assertGreater(current['wt_01_node']['metrics']['gearbox_oil_temp_c'], 88)
        self.assertEqual(current['wt_04_node']['metrics']['active_power_mw'], 0)
        expected = baseline['substation_gw']['metrics']['total_farm_power_mw']
        for key in ('wt_01_node', 'wt_04_node'):
            expected -= baseline[key]['metrics']['active_power_mw'] - current[key]['metrics']['active_power_mw']
        self.assertAlmostEqual(current['substation_gw']['metrics']['total_farm_power_mw'], round(expected * .4, 3), places=3)
        self.assertEqual(current['wt_09_node'], baseline['wt_09_node'])
        self.assertTrue(all(record['operation_mode'] == 'normal' and 'is_anomaly' not in record and
                            'edge_ai' not in record for record in payload['data']))
        local.save_config('normal', 'wt_01_node')
        _, current = self.snapshot()
        self.assertEqual(current['wt_01_node'], baseline['wt_01_node'])
        self.assertEqual(current['wt_04_node']['metrics']['active_power_mw'], 0)
        self.assertEqual(local.load_config()['scenarios']['substation_gw'], 'telemetry_spoof')

    def test_all_turbines_and_station_can_fail_simultaneously(self):
        for device in TURBINES:
            local.save_config('grid_disconnect', device)
        local.save_config('failure', 'substation_gw')
        _, records = self.snapshot()
        self.assertEqual(len(local.load_config()['scenarios']), len(DEVICE_ORDER))
        self.assertTrue(all(records[device]['metrics']['active_power_mw'] == 0 for device in TURBINES))
        self.assertEqual(records['substation_gw']['metrics']['total_farm_power_mw'], 0)
        self.assertEqual(records['substation_gw']['metrics']['station_power_status'], 'OUTAGE')
        analyzed = HybridTelemetryAnalyzer.load_default().analyze_payload(self.model.snapshot())
        for record in analyzed['data']:
            expected = 'failure' if record['device_id'] == 'substation_gw' else 'grid_disconnect'
            self.assertTrue(record['is_anomaly'], record['device_id'])
            self.assertEqual(record['ml_analysis']['predicted_class'], expected)

    def test_ml_and_incident_reports_can_track_simultaneous_anomalies(self):
        local.save_config('gearbox_overheat', 'wt_01_node')
        local.save_config('generator_overheat', 'wt_04_node')
        local.save_config('failure', 'substation_gw')
        analyzer = HybridTelemetryAnalyzer.load_default()
        payload, _ = self.snapshot()
        analyzed = analyzer.analyze_payload(payload)
        by_id = {record['device_id']: record for record in analyzed['data']}
        for device, expected in local.load_config()['scenarios'].items():
            self.assertTrue(by_id[device]['is_anomaly'], device)
            self.assertEqual(by_id[device]['ml_analysis']['predicted_class'], expected)
        incidents = IncidentTelemetryManager(self.root / 'incidents', monotonic=lambda: self.clock[0],
                                              utcnow=lambda: self.start + timedelta(seconds=self.clock[0]))
        self.assertEqual(incidents.ingest(analyzed), [])
        self.assertTrue(set(local.load_config()['scenarios']).issubset(incidents.active))
        self.assertGreaterEqual(len(list((self.root / 'incidents').glob('*.jsonl'))), 3)
        local.save_config('normal', 'wt_04_node')
        self.clock[0] += 1
        self.assertEqual(incidents.ingest(analyzer.analyze_payload(self.model.snapshot())), [])
        self.assertNotIn('wt_04_node', incidents.active)
        self.assertIn('wt_01_node', incidents.active)
        self.assertIn('substation_gw', incidents.active)

    def test_simulator_highlights_multiple_devices_and_reset_is_local(self):
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=True):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                one = window.device_tiles['wt_01_node']
                four = window.device_tiles['wt_04_node']
                one.scenario_tiles['gearbox_overheat'].invoke()
                four.scenario_tiles['grid_disconnect'].invoke()
                self.assertTrue(one.scenario_tiles['gearbox_overheat'].selected)
                self.assertTrue(four.scenario_tiles['grid_disconnect'].selected)
                self.assertIn('2', window.current.get())
                one.scenario_tiles['normal'].invoke()
                self.assertTrue(one.scenario_tiles['normal'].selected)
                self.assertTrue(four.scenario_tiles['grid_disconnect'].selected)
            finally:
                window.update_idletasks()
                window.close()

    def test_simulator_keeps_independent_choices_with_administration_open(self):
        profiles = {'selected': 'Test', 'servers': {'Test': 'http://127.0.0.1/api'}}
        with patch('administracja.settings.load_settings', return_value=profiles), \
             patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=True):
            admin = AdminApp()
            simulator = LocalSimulatorApp()
            admin.withdraw()
            simulator.withdraw()
            try:
                simulator.device_tiles['wt_01_node'].scenario_tiles['gearbox_overheat'].invoke()
                simulator.device_tiles['wt_04_node'].scenario_tiles['grid_disconnect'].invoke()
                self.assertEqual(local.load_config()['scenarios']['wt_01_node'], 'gearbox_overheat')
                self.assertEqual(local.load_config()['scenarios']['wt_04_node'], 'grid_disconnect')
                simulator.device_tiles['wt_04_node'].scenario_tiles['normal'].invoke()
                self.assertEqual(local.load_config()['scenarios']['wt_01_node'], 'gearbox_overheat')
                self.assertNotIn('wt_04_node', local.load_config()['scenarios'])
            finally:
                simulator.update_idletasks()
                simulator.close()
                admin.update_idletasks()
                admin.destroy()

    def test_separate_processes_do_not_overwrite_each_others_choices(self):
        application = Path(local.__file__).resolve().parent
        barrier = self.root / 'start'
        code = ("import sys,time;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
                "import lokalny_model as m;m.CONFIG=Path(sys.argv[2]);"
                "p=Path(sys.argv[3]);"
                "exec('while not p.exists():\\n time.sleep(.005)');"
                "m.save_config('gearbox_overheat',sys.argv[4])")
        processes = [subprocess.Popen([sys.executable, '-c', code, str(application), str(local.CONFIG), str(barrier), device],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                     for device in TURBINES]
        barrier.touch()
        for process in processes:
            _, stderr = process.communicate(timeout=25)
            self.assertEqual(process.returncode, 0, stderr.decode(errors='replace'))
        self.assertEqual(local.load_config()['scenarios'], {device: 'gearbox_overheat' for device in TURBINES})


if __name__ == '__main__':
    unittest.main()
