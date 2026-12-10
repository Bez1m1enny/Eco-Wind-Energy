from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import gc
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import lokalny_model as local
import telemetry_settings as settings
from administracja import AdminApp
from app import EcoWindApp
from historia_pomiarow import MeasurementHistoryManager
from local_broker import LocalBroker
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from symulator_lokalny import LocalHTTPServer, LocalSimulatorApp
from telemetry_api import fetch_telemetry
from local_tls import client_context


def fixtures():
    base = []
    for device in ('wt_01_node', 'wt_04_node'):
        base.append({'device_id': device, 'device_name': device, 'timestamp': 'oryginalny',
                     'metrics': {'wind_speed_m_s': 10, 'rotor_rpm': 14, 'active_power_mw': 3,
                                 'blade_pitch_deg': 4, 'gearbox_oil_temp_c': 61,
                                 'tinyml_quantized_int8_anomaly_score': .05}, 'edge_ai': {}})
    base.append({'device_id': 'substation_gw', 'device_name': 'stacja',
                 'metrics': {'total_farm_power_mw': 100, 'connected_turbines_online': 40,
                             'radio_link_utilization_kbps': 29, 'peer_connection_attempts_min': 0}})
    normal = dict(base[0], operation_mode='normal', is_anomaly=False)
    resonance = dict(base[0], operation_mode='gearbox_resonance', is_anomaly=True,
                     metrics={**base[0]['metrics'], 'gearbox_oil_temp_c': 85.4,
                              'tinyml_quantized_int8_anomaly_score': .924})
    return base, normal, resonance


class LocalSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='eco-sim-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_patch = patch.object(local, 'CONFIG', self.root / 'config.json')
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.base, self.normal, self.resonance = fixtures()
        self.clock = [10.0]
        self.model = local.LocalTelemetryModel(baselines=self.base,
                                               clock=lambda: self.clock[0],
                                               utcnow=lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))

    def tearDown(self):
        # Wiele niezależnych okien Tk w testach musi zostać zebranych w wątku Tk.
        gc.collect()

    def test_wt01_uses_synthetic_baseline_not_archived_or_incident_data(self):
        archive = [dict(record) for record in self.base]
        archive[0] = {**archive[0], 'metrics': {**archive[0]['metrics'], 'wind_speed_m_s': 99}}
        with patch.object(local, 'load_archived_telemetry', return_value=archive), \
             patch.object(Path, 'open', side_effect=AssertionError('Symulator nie powinien czytać plików incydentów')):
            model = local.LocalTelemetryModel(clock=lambda: 0.0,
                                              utcnow=lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
            record = model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data'][0]
        self.assertEqual(record['metrics']['wind_speed_m_s'], local.WT01_SYNTHETIC_BASELINE['metrics']['wind_speed_m_s'])
        self.assertNotEqual(record['metrics']['wind_speed_m_s'], 99)
        with patch.object(local, 'load_archived_telemetry', return_value=self.base[1:]):
            model = local.LocalTelemetryModel(clock=lambda: 0.0)
        self.assertIn('wt_01_node', model.baselines)

    def test_wt01_wt04_and_station_generate_changing_stable_normal_telemetry(self):
        results = []
        for tick in range(12):
            self.clock[0] = 10.0 + tick
            data = self.model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data']
            results.append({item['device_id']: item for item in data})
        station = [item['substation_gw']['metrics'] for item in results]
        for device in ('wt_01_node', 'wt_04_node'):
            turbine = [item[device]['metrics'] for item in results]
            for key in ('wind_speed_m_s', 'rotor_rpm', 'active_power_mw', 'gearbox_oil_temp_c',
                        'generator_winding_temp_c'):
                self.assertGreater(len({item[key] for item in turbine}), 1, (device, key))
            self.assertTrue(all(item['active_power_mw'] >= 0 for item in turbine))
        for key in ('total_farm_power_mw', 'radio_link_utilization_kbps'):
            self.assertGreater(len({item[key] for item in station}), 1, key)
        self.assertTrue(all(item['connected_turbines_online'] == len(local.TURBINES) for item in station))
        self.assertTrue(all('is_anomaly' not in record for result in results for record in result.values()))
        self.assertEqual(self.base[1]['metrics']['wind_speed_m_s'], 10)
        self.assertEqual(self.base[2]['metrics']['total_farm_power_mw'], 100)
        self.assertEqual(self.model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data'],
                         list(results[-1].values()))

    def test_replay_freezes_turbines_and_station_while_normal_values_change(self):
        for target, key in (('wt_01_node', 'wind_speed_m_s'), ('wt_04_node', 'wind_speed_m_s'), ('substation_gw', 'total_farm_power_mw')):
            self.clock[0] = 14.0
            first = self.model.snapshot({'scenario': 'telemetry_replay', 'device_id': target})
            self.clock[0] = 19.0
            second = self.model.snapshot({'scenario': 'telemetry_replay', 'device_id': target})
            normal = self.model.snapshot({'scenario': 'normal', 'device_id': target})
            def value(payload):
                return next(item for item in payload['data'] if item['device_id'] == target)['metrics'][key]
            self.assertEqual(value(first), value(second))
            self.assertNotEqual(value(second), value(normal))

    def test_scenarios_are_marked_simulated_and_affect_only_target(self):
        for target in local.DEVICES:
            for scenario in local.available_scenarios(target):
                with self.subTest(scenario=scenario, target=target):
                    result = self.model.snapshot({'scenario': scenario, 'device_id': target})
                    records = {record['device_id']: record for record in result['data']}
                    self.assertEqual(set(records), set(local.DEVICES))
                    self.assertEqual(result['simulation'], {'simulated': True, 'source': 'lokalny_symulator'})
                    for record in records.values():
                        self.assertEqual(record['simulation'], {'simulated': True})
                        self.assertEqual(record['operation_mode'], 'normal')
                        self.assertNotIn('is_anomaly', record)
                        self.assertNotIn('security_alert', record)
                        self.assertNotIn('edge_ai', record)
                        self.assertNotIn('tinyml_quantized_int8_anomaly_score', record['metrics'])
                        self.assertNotIn('telemetry_integrity_status', record['metrics'])
                    if target != 'wt_04_node':
                        continue
                    if scenario == 'gearbox_overheat':
                        self.assertGreater(records['wt_04_node']['metrics']['gearbox_oil_temp_c'], 61)
                        self.assertEqual(records['wt_04_node']['metrics']['active_power_mw'], 2.25)
                    elif scenario == 'generator_overheat':
                        self.assertGreater(records['wt_04_node']['metrics']['generator_winding_temp_c'], 64)
                        self.assertEqual(records['wt_04_node']['metrics']['active_power_mw'], 1.65)
                    elif scenario == 'pitch_fault':
                        self.assertEqual(records['wt_04_node']['metrics']['pitch_control_status'], 'FAULT')
                        self.assertEqual(records['wt_04_node']['metrics']['blade_pitch_deg'], 20)
                        self.assertEqual(records['wt_04_node']['metrics']['blade_pitch_target_deg'], 4)
                        self.assertEqual(records['wt_04_node']['metrics']['active_power_mw'], .9)
                    elif scenario == 'grid_disconnect':
                        self.assertEqual(records['wt_04_node']['metrics']['grid_breaker_status'], 'OPEN')
                        self.assertEqual(records['wt_04_node']['metrics']['active_power_mw'], 0)
                        self.assertEqual(records['wt_04_node']['metrics']['blade_pitch_target_deg'], 90)
                        self.assertEqual(records['wt_04_node']['metrics']['pitch_control_status'], 'SHUTDOWN')
                        self.assertAlmostEqual(records['substation_gw']['metrics']['total_farm_power_mw'],
                                               self.model.baselines['substation_gw']['metrics']['total_farm_power_mw'] - 3, places=3)
                        self.assertEqual(records['substation_gw']['metrics']['connected_turbines_online'], len(local.TURBINES))
                    elif scenario == 'telemetry_replay':
                        self.assertEqual(records['wt_04_node']['metrics']['wind_speed_m_s'], 10)
                    elif scenario == 'telemetry_spoof':
                        self.assertEqual(records['wt_04_node']['metrics']['wind_speed_m_s'], 24)
                    elif scenario == 'telemetry_drop':
                        self.assertNotIn('wind_speed_m_s', records['wt_04_node']['metrics'])
                    else:
                        self.assertEqual(records['substation_gw']['metrics']['connected_turbines_online'], len(local.TURBINES))
        self.assertEqual(self.base[1]['metrics']['active_power_mw'], 3)

    def test_scenario_changes_are_persistent_validated_and_resettable(self):
        self.assertEqual(local.load_config(), local.DEFAULT)
        local.save_config('grid_disconnect', 'wt_01_node')
        self.assertEqual(self.model.snapshot()['data'][0]['metrics']['active_power_mw'], 0)
        self.assertEqual(self.model.snapshot()['data'][0]['operation_mode'], 'normal')
        with self.assertRaises(ValueError):
            local.save_config('invalid', 'wt_01_node')
        self.assertEqual(local.load_config()['scenario'], 'grid_disconnect')
        local.save_config('normal', 'wt_01_node')
        self.assertGreater(self.model.snapshot()['data'][0]['metrics']['active_power_mw'], 0)

    def test_removed_scenario_configuration_is_read_as_normal(self):
        local.CONFIG.write_text(json.dumps({'scenario': 'resonance', 'device_id': 'wt_01_node'}), encoding='utf-8')
        self.assertEqual(local.load_config(), local.DEFAULT)
        with self.assertRaises(ValueError):
            self.model.snapshot({'scenario': 'resonance', 'device_id': 'wt_01_node'})
        local.CONFIG.write_text(json.dumps({'scenario': 'failure', 'device_id': 'wt_01_node'}), encoding='utf-8')
        self.assertEqual(local.load_config(), local.DEFAULT)
        with self.assertRaisesRegex(ValueError, 'tylko dla stacji'):
            local.save_config('failure', 'wt_01_node')
        for scenario in ('cyberattack', 'login_attempts'):
            local.CONFIG.write_text(json.dumps({'scenario': scenario, 'device_id': 'wt_01_node'}), encoding='utf-8')
            self.assertEqual(local.load_config(), local.DEFAULT)

    def test_removed_turbine_configuration_does_not_block_simulator(self):
        previous = {'scenario': 'grid_disconnect', 'device_id': 'wt_07_node'}
        local.CONFIG.write_text(json.dumps(previous), encoding='utf-8')
        self.assertEqual(local.load_config(), local.DEFAULT)
        self.assertEqual(json.loads(local.CONFIG.read_text(encoding='utf-8')), previous)
        self.assertEqual(len(self.model.snapshot()['data']), 9)

    def test_turbine_faults_change_expected_metrics_and_normal_restores_them(self):
        for target in local.TURBINES:
            with self.subTest(target=target):
                normal = self.model.snapshot({'scenario': 'normal', 'device_id': target})
                baseline = next(item for item in normal['data'] if item['device_id'] == target)['metrics']
                for scenario in local.TURBINE_FAULTS:
                    result = self.model.snapshot({'scenario': scenario, 'device_id': target})
                    device = next(item for item in result['data'] if item['device_id'] == target)
                    other = next(item for item in result['data'] if item['device_id'] in local.TURBINES and item['device_id'] != target)
                    self.assertTrue(device['simulation']['simulated'])
                    self.assertEqual(device['operation_mode'], 'normal')
                    self.assertNotIn('is_anomaly', other)
                    self.assertLess(device['metrics']['active_power_mw'], baseline['active_power_mw'])
                self.assertEqual(self.model.snapshot({'scenario': 'normal', 'device_id': target})['data'], normal['data'])
        self.clock[0] += 8
        first = self.model.snapshot({'scenario': 'gearbox_overheat', 'device_id': 'wt_01_node'})['data'][0]['metrics']['gearbox_oil_temp_c']
        self.clock[0] += 8
        second = self.model.snapshot({'scenario': 'gearbox_overheat', 'device_id': 'wt_01_node'})['data'][0]['metrics']['gearbox_oil_temp_c']
        self.assertNotEqual(first, second)

    def test_cyber_scenarios_are_distinct_and_normal_restores_values(self):
        for target in local.TURBINES:
            normal = self.model.snapshot({'scenario': 'normal', 'device_id': target})
            baseline = {record['device_id']: record for record in normal['data']}
            for scenario in ('telemetry_replay', 'telemetry_spoof', 'telemetry_drop'):
                with self.subTest(target=target, scenario=scenario):
                    result = self.model.snapshot({'scenario': scenario, 'device_id': target})
                    records = {record['device_id']: record for record in result['data']}
                    metrics = records[target]['metrics']
                    self.assertNotIn('is_anomaly', records[target])
                    self.assertEqual(records[target]['simulation'], {'simulated': True})
                    self.assertEqual(records[target]['operation_mode'], 'normal')
                    self.assertEqual(records['substation_gw'], baseline['substation_gw'])
                    other = next(key for key in local.TURBINES if key != target)
                    self.assertEqual(records[other], baseline[other])
                    if scenario == 'telemetry_spoof':
                        self.assertNotEqual(metrics['wind_speed_m_s'], baseline[target]['metrics']['wind_speed_m_s'])
                        self.assertEqual(metrics['active_power_mw'], baseline[target]['metrics']['active_power_mw'])
                    elif scenario == 'telemetry_drop':
                        self.assertNotIn('wind_speed_m_s', metrics)
                        self.assertNotIn('active_power_mw', metrics)
                    else:
                        self.assertEqual(metrics['active_power_mw'], baseline[target]['metrics']['active_power_mw'])
            self.assertEqual(self.model.snapshot({'scenario': 'normal', 'device_id': target}), normal)

    def test_replay_repeats_earlier_sample_without_exposing_scenario(self):
        self.clock[0] += 10
        normal = self.model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data'][0]
        replay = self.model.snapshot({'scenario': 'telemetry_replay', 'device_id': 'wt_01_node'})['data'][0]
        self.assertNotEqual(normal['metrics']['wind_speed_m_s'], replay['metrics']['wind_speed_m_s'])
        self.assertEqual(replay['metrics']['wind_speed_m_s'], 10)
        self.assertEqual(replay['simulation'], {'simulated': True})
        self.clock[0] += 1
        repeated = self.model.snapshot({'scenario': 'telemetry_replay', 'device_id': 'wt_01_node'})['data'][0]
        self.assertEqual(repeated['metrics']['wind_speed_m_s'], replay['metrics']['wind_speed_m_s'])
        self.assertEqual(repeated['metrics']['active_power_mw'], replay['metrics']['active_power_mw'])

    def test_station_scenarios_are_simulated_and_turbine_faults_are_rejected(self):
        normal = self.model.snapshot({'scenario': 'normal', 'device_id': 'substation_gw'})
        baseline = {record['device_id']: record for record in normal['data']}
        for scenario in ('normal', 'telemetry_replay', 'telemetry_spoof', 'telemetry_drop', 'failure', 'communication_failure'):
            with self.subTest(scenario=scenario):
                result = self.model.snapshot({'scenario': scenario, 'device_id': 'substation_gw'})
                records = {record['device_id']: record for record in result['data']}
                station = records['substation_gw']
                self.assertNotIn('is_anomaly', station)
                self.assertNotIn('is_anomaly', records['wt_01_node'])
                self.assertTrue(station['simulation']['simulated'])
                for turbine in local.TURBINES:
                    self.assertEqual(records[turbine], baseline[turbine])
                if scenario == 'telemetry_replay':
                    self.assertEqual(station['metrics']['total_farm_power_mw'], baseline['substation_gw']['metrics']['total_farm_power_mw'])
                    self.assertEqual(station['metrics']['connected_turbines_online'], len(local.TURBINES))
                if scenario == 'telemetry_spoof':
                    self.assertEqual(station['metrics']['total_farm_power_mw'], round(baseline['substation_gw']['metrics']['total_farm_power_mw'] * .4, 3))
                    self.assertEqual(station['metrics']['connected_turbines_online'], len(local.TURBINES))
                if scenario == 'telemetry_drop':
                    self.assertNotIn('total_farm_power_mw', station['metrics'])
                    self.assertNotIn('connected_turbines_online', station['metrics'])
                if scenario == 'failure':
                    self.assertEqual(station['operation_mode'], 'normal')
                    self.assertEqual(station['metrics']['total_farm_power_mw'], 0)
                    self.assertEqual(station['metrics']['connected_turbines_online'], 0)
                    self.assertEqual(station['metrics']['station_power_status'], 'OUTAGE')
                    self.assertEqual(station['metrics']['radio_link_status'], 'OFFLINE')
                    self.assertEqual(records['wt_01_node']['metrics']['active_power_mw'], 3)
                if scenario == 'communication_failure':
                    self.assertEqual(station['operation_mode'], 'normal')
                    self.assertEqual(station['metrics']['total_farm_power_mw'], baseline['substation_gw']['metrics']['total_farm_power_mw'])
                    self.assertEqual(station['metrics']['connected_turbines_online'], 0)
                    self.assertEqual(station['metrics']['radio_link_utilization_kbps'], 0)
                    self.assertEqual(station['metrics']['radio_link_status'], 'OFFLINE')
                    self.assertEqual(station['metrics']['station_power_status'], 'OK')
                    self.assertGreater(station['metrics']['peer_connection_attempts_min'], 0)
        local.save_config('failure', 'substation_gw')
        self.assertEqual(local.load_config()['device_id'], 'substation_gw')
        for scenario in local.TURBINE_ONLY:
            with self.subTest(scenario=scenario), self.assertRaisesRegex(ValueError, 'tylko dla turbin'):
                local.save_config(scenario, 'substation_gw')
        self.assertEqual(local.load_config()['scenario'], 'failure')
        self.assertEqual(self.model.snapshot({'scenario': 'normal', 'device_id': 'substation_gw'}), normal)
        for scenario in local.STATION_ONLY:
            for turbine in local.TURBINES:
                with self.subTest(scenario=scenario, turbine=turbine), self.assertRaisesRegex(ValueError, 'tylko dla stacji'):
                    local.save_config(scenario, turbine)

    def test_scenarios_are_inside_device_cards_without_telemetry_values(self):
        url = self.start_server()
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=True):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                station = window.device_tiles['substation_gw']
                self.assertEqual(set(window.device_tiles), set(local.DEVICES))
                for device_id, card in window.device_tiles.items():
                    expected = set(local.available_scenarios(device_id))
                    self.assertEqual(set(card.scenario_tiles), expected)
                    self.assertFalse(hasattr(card, 'values'))
                    self.assertTrue(card.scenario_tiles['normal'].selected)
                self.assertFalse(hasattr(window, '_readings'))
                self.assertNotIn('gearbox_overheat', station.scenario_tiles)
                for key in ('telemetry_replay', 'telemetry_spoof', 'telemetry_drop', 'communication_failure'):
                    station.scenario_tiles[key].invoke()
                    self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': key, 'device_id': 'substation_gw'})
                    self.assertEqual(fetch_telemetry(url)['data'][2]['simulation'], {'simulated': True})
                    self.assertTrue(station.scenario_tiles[key].selected)
                station.scenario_tiles['failure'].invoke()
                self.assertTrue(station.scenario_tiles['failure'].selected)
                self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'failure', 'device_id': 'substation_gw'})
                self.assertEqual(fetch_telemetry(url)['data'][2]['metrics']['total_farm_power_mw'], 0)
                self.assertIn('Zanik zasilania', station.status.get())
                self.assertEqual(local.load_config()['device_id'], 'substation_gw')
                turbine = window.device_tiles['wt_01_node']
                turbine.scenario_tiles['gearbox_overheat'].invoke()
                self.assertTrue(turbine.scenario_tiles['gearbox_overheat'].selected)
                self.assertTrue(station.scenario_tiles['failure'].selected)
                for key in local.available_scenarios('wt_01_node'):
                    turbine.scenario_tiles[key].invoke()
                    self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': key, 'device_id': 'wt_01_node'})
                    self.assertEqual([name for name, tile in turbine.scenario_tiles.items() if tile.selected], [key])
                turbine.scenario_tiles['normal'].invoke()
                last_turbine = window.device_tiles['wt_40_node']
                last_turbine.scenario_tiles['grid_disconnect'].invoke()
                self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'grid_disconnect', 'device_id': 'wt_40_node'})
                records = {record['device_id']: record for record in fetch_telemetry(url)['data']}
                self.assertEqual(records['wt_40_node']['metrics']['active_power_mw'], 0)
                self.assertGreater(records['wt_01_node']['metrics']['active_power_mw'], 0)
                local.save_config('telemetry_replay', 'wt_04_node')
                window.refresh_current()
                self.assertTrue(window.device_tiles['wt_04_node'].scenario_tiles['telemetry_replay'].selected)
                self.assertTrue(station.scenario_tiles['failure'].selected)
                station.scenario_tiles['normal'].invoke()
                self.assertTrue(station.scenario_tiles['normal'].selected)
                self.assertTrue(window.device_tiles['wt_04_node'].scenario_tiles['telemetry_replay'].selected)
            finally:
                window.update_idletasks()
                window.close()

    def test_compact_scenario_tiles_fit_and_keep_their_labels(self):
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=True):
            window = LocalSimulatorApp()
            window.attributes('-alpha', 0)
            try:
                window.geometry('950x700')
                window.update()
                for card in window.device_tiles.values():
                    for index, tile in enumerate(card.scenario_tiles.values()):
                        self.assertEqual((tile.grid_info()['row'], tile.grid_info()['column']), divmod(index, 3))
                        for label in (tile.title, tile.description):
                            self.assertLessEqual(label.winfo_reqwidth(), label.winfo_width())
                            self.assertLessEqual(label.winfo_reqheight(), label.winfo_height())
                window.geometry('1120x760')
                window.update()
                tile = window.device_tiles['wt_40_node'].scenario_tiles['normal']
                self.assertLess(tile.winfo_width(), 120)
                tile.invoke()
                self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'normal', 'device_id': 'wt_40_node'})
            finally:
                window.close()

    def test_new_standalone_session_defaults_to_normal(self):
        local.save_config('grid_disconnect', 'wt_04_node')
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=lambda _address, model: LocalHTTPServer(('127.0.0.1', 0), model)):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                self.assertEqual(local.load_config(), local.DEFAULT)
                self.assertTrue(all(card.scenario_tiles['normal'].selected for card in window.device_tiles.values()))
            finally:
                window.update_idletasks()
                window.close()

    def test_failed_scenario_write_does_not_show_it_as_active(self):
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=True):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                with patch('symulator_lokalny.save_config', side_effect=OSError('brak zapisu')), \
                     patch('symulator_lokalny.messagebox.showerror') as error:
                    window.device_tiles['wt_04_node'].scenario_tiles['grid_disconnect'].invoke()
                error.assert_called_once()
                self.assertEqual(local.load_config(), local.DEFAULT)
                self.assertTrue(window.device_tiles['wt_04_node'].scenario_tiles['normal'].selected)
                self.assertFalse(window.device_tiles['wt_04_node'].scenario_tiles['grid_disconnect'].selected)
            finally:
                window.update_idletasks()
                window.close()

    def test_scenario_click_does_not_claim_success_when_server_is_offline(self):
        with patch('symulator_lokalny.LocalTelemetryModel', return_value=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', return_value=False):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                with patch('symulator_lokalny.messagebox.showerror') as error:
                    window.device_tiles['wt_04_node'].scenario_tiles['grid_disconnect'].invoke()
                error.assert_called_once()
                self.assertIn('nie działa', error.call_args.args[1])
                self.assertEqual(local.load_config(), local.DEFAULT)
                self.assertTrue(window.device_tiles['wt_04_node'].scenario_tiles['normal'].selected)
            finally:
                window.update_idletasks()
                window.close()

    def start_server(self):
        server = LocalHTTPServer(('127.0.0.1', 0), self.model)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        def close():
            server.shutdown()
            server.server_close()
            thread.join(2)
        self.addCleanup(close)
        url = f'https://127.0.0.1:{server.server_port}/api/telemetry?scenario=scenariusz_7'
        patcher = patch('telemetry_api.LOCAL_URL', url)
        patcher.start()
        self.addCleanup(patcher.stop)
        return url

    def test_http_server_interoperates_with_telemetry_api_and_has_no_control_post(self):
        with self.assertRaises(ValueError):
            LocalHTTPServer(('0.0.0.0', 0), self.model)
        url = self.start_server()
        local.save_config('grid_disconnect', 'wt_04_node')
        payload = fetch_telemetry(url)
        self.assertEqual(payload['data'][1]['operation_mode'], 'normal')
        self.assertEqual(payload['data'][1]['metrics']['active_power_mw'], 0)
        connection = HTTPSConnection('127.0.0.1', int(url.split(':')[2].split('/')[0]), timeout=2, context=client_context())
        try:
            connection.request('POST', '/api/telemetry', body='{}')
            response = connection.getresponse()
            self.assertEqual(response.status, 501)
            response.read()
        finally:
            connection.close()
        self.assertEqual(local.load_config()['scenario'], 'grid_disconnect')

    def test_simulator_requires_https_and_verified_certificate(self):
        self.start_server()
        from urllib.error import URLError
        from urllib.request import urlopen
        import socket
        from telemetry_api import LOCAL_URL
        port = int(LOCAL_URL.split(':')[2].split('/')[0])
        with self.assertRaises(URLError):
            urlopen(f'https://127.0.0.1:{port}/api/identity', timeout=3)
        with socket.create_connection(('127.0.0.1', port), timeout=3) as raw:
            raw.settimeout(3)
            raw.sendall(b'GET /api/identity HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n')
            try:
                reply = raw.recv(1024)
            except ConnectionResetError:
                reply = b''
            self.assertNotIn(b'200 OK', reply)
            self.assertNotIn(b'eco-wind-local', reply)
        with socket.create_connection(('127.0.0.1', port), timeout=3) as raw:
            with client_context().wrap_socket(raw, server_hostname='127.0.0.1') as tls:
                self.assertIn(tls.version(), ('TLSv1.2', 'TLSv1.3'))

    def test_admin_can_select_local_server_without_overwriting_other_profile(self):
        with patch.object(settings, 'SETTINGS', self.root / 'servers.json'):
            settings.save_settings({'selected': local.LOCAL_NAME, 'servers': {local.LOCAL_NAME: 'https://other.example/api'}})
            window = AdminApp()
            window.withdraw()
            try:
                local_name = next(name for name, url in window.config_data['servers'].items() if url == local.LOCAL_URL)
                window.listbox.selection_clear(0, 'end')
                window.listbox.selection_set(window.names.index(local_name))
                window.choose()
                window.save()
                data = settings.load_settings()
                self.assertEqual(data['servers'][local.LOCAL_NAME], 'https://other.example/api')
                self.assertEqual(data['servers'][data['selected']], local.LOCAL_URL)
            finally:
                window.update_idletasks()
                window.destroy()

    def test_simulated_anomalies_are_identified_in_event_log(self):
        recorder = Mock(return_value=True)
        window = SimpleNamespace(api_anomaly_state={}, record_incident=recorder)
        sample = {'device_id': 'wt_01_node', 'is_anomaly': True, 'simulation': {'simulated': True}}
        EcoWindApp.record_api_anomalies(window, [sample])
        self.assertEqual(recorder.call_args.args[1], 'symulacja_api')
        sample['is_anomaly'] = False
        EcoWindApp.record_api_anomalies(window, [sample])
        self.assertEqual(recorder.call_args.args[1], 'symulacja_api')

    def test_complete_flow_admin_http_mqtt_gui_and_reports(self):
        url = self.start_server()
        with patch.object(settings, 'SETTINGS', self.root / 'servers.json'), \
             patch('administracja.LOCAL_URL', url), patch('app.load_archived_telemetry', return_value=[]), \
             patch('app.zapisz_zdarzenie'), \
             patch('app.MeasurementHistoryManager', side_effect=lambda: MeasurementHistoryManager(self.root / 'history')), \
             patch('app.IncidentTelemetryManager', side_effect=lambda: IncidentTelemetryManager(self.root / 'incidents')):
            admin = AdminApp()
            admin.withdraw()
            local_name = next(name for name, value in admin.config_data['servers'].items() if value == url)
            admin.listbox.selection_clear(0, 'end')
            admin.listbox.selection_set(admin.names.index(local_name))
            admin.choose()
            admin.save()
            self.assertEqual(settings.selected_url(), url)
            local.save_config('telemetry_replay', 'wt_04_node')
            import socket
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            broker = LocalBroker(port, data_dir=self.root / 'broker')
            app = EcoWindApp(broker=broker, ml_enabled=False)
            app.withdraw()
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and 'wt_04_node' not in app.api_records:
                    app.update()
                    time.sleep(.02)
                self.assertIn('wt_04_node', app.api_records, app.api_status.get())
                self.assertIn('SYMULACJA', app.api_status.get())
                self.assertEqual(app.api_records['wt_04_node']['operation_mode'], 'normal')
                self.assertNotIn('is_anomaly', app.api_records['wt_04_node'])
                local.save_config('grid_disconnect', 'wt_04_node')
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and app.api_records['wt_04_node']['metrics']['active_power_mw'] != 0:
                    app.update()
                    time.sleep(.02)
                self.assertEqual(app.api_records['wt_04_node']['metrics']['active_power_mw'], 0)
                local.save_config('normal', 'wt_04_node')
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and app.api_records['wt_04_node']['metrics']['active_power_mw'] == 0:
                    app.update()
                    time.sleep(.02)
                self.assertGreater(app.api_records['wt_04_node']['metrics']['active_power_mw'], 0)
                local.save_config('failure', 'substation_gw')
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and app.api_records['substation_gw']['metrics']['total_farm_power_mw'] != 0:
                    app.update()
                    time.sleep(.02)
                self.assertEqual(app.api_records['substation_gw']['operation_mode'], 'normal')
                self.assertEqual(app.api_records['substation_gw']['metrics']['total_farm_power_mw'], 0)
                self.assertNotIn('is_anomaly', app.api_records['wt_01_node'])
                self.assertIn('oczekują na analizę', app.api_anomaly_summary.get())
                app.close()
                deadline = time.monotonic() + 5
                while app.telemetry_worker.is_alive() and time.monotonic() < deadline:
                    app.update()
                    time.sleep(.01)
                reports = list((self.root / 'incidents').glob('*.jsonl'))
                self.assertEqual(reports, [])
                history = list((self.root / 'history').rglob('*.jsonl'))
                self.assertEqual(len(history), len(local.DEVICES))
                self.assertTrue(all(json.loads(p.read_text(encoding='utf-8').splitlines()[0])['pomiar']['simulation']['simulated'] for p in history))
            finally:
                if not app.closing:
                    app.close()
                admin.update_idletasks()
                admin.destroy()


if __name__ == '__main__':
    unittest.main()
