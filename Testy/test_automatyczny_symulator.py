from datetime import datetime, timezone
import json
import gc
from pathlib import Path
from queue import Empty
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from administracja import AdminApp
from app import EcoWindApp
from historia_pomiarow import MeasurementHistoryManager
from local_broker import LocalBroker
from local_identity import is_local_simulator
import lokalny_model as local
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from symulator_lokalny import LocalHTTPServer, LocalSimulatorApp
import telemetry_settings as settings
from test_lokalny_symulator import fixtures
from zarzadzanie_symulatorem import LocalSimulatorManager


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_for(predicate, timeout=6, update=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if update:
            update()
        if predicate():
            return True
        time.sleep(.025)
    return False


class AutoSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='eco-auto-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = patch.object(local, 'CONFIG', self.root / 'sim.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base, self.normal, self.resonance = fixtures()
        self.port = free_port()
        self.manager = None

    def model(self):
        return local.LocalTelemetryModel(baselines=self.base,
                                         utcnow=lambda: datetime.now(timezone.utc))

    def tearDown(self):
        if self.manager:
            self.manager.stop()
        gc.collect()

    def test_admin_lists_local_source_without_changing_active_server(self):
        with patch.object(settings, 'SETTINGS', self.root / 'servers.json'):
            settings.save_settings({'selected': 'API', 'servers': {'API': settings.DEFAULT_URL}})
            admin = AdminApp()
            admin.withdraw()
            try:
                self.assertIn(local.LOCAL_NAME, admin.names)
                self.assertEqual(settings.selected_url(), settings.DEFAULT_URL)
                admin.listbox.selection_clear(0, 'end')
                admin.listbox.selection_set(admin.names.index(local.LOCAL_NAME))
                admin.choose()
                admin.save()
                self.assertEqual(settings.selected_url(), local.LOCAL_URL)
                self.assertEqual(settings.load_settings()['servers']['API'], settings.DEFAULT_URL)
            finally:
                admin.update_idletasks()
                admin.destroy()

    def test_manager_starts_and_stops_its_own_server(self):
        local.save_config('grid_disconnect', 'wt_04_node')
        self.manager = LocalSimulatorManager(self.port, model_factory=self.model)
        self.manager.set_enabled(True)
        self.manager.start()
        self.assertTrue(wait_for(lambda: is_local_simulator(self.port)))
        self.assertEqual(local.load_config(), local.DEFAULT)
        local.save_config('telemetry_replay', 'wt_04_node')
        self.manager.set_enabled(False)
        self.assertTrue(wait_for(lambda: not is_local_simulator(self.port)))
        self.manager.set_enabled(True)
        self.assertTrue(wait_for(lambda: is_local_simulator(self.port)))
        self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'telemetry_replay', 'device_id': 'wt_04_node'})
        self.manager.stop()
        self.assertFalse(is_local_simulator(self.port))

    def test_external_server_is_not_stopped_and_manager_takes_over_when_it_exits(self):
        local.save_config('grid_disconnect', 'wt_04_node')
        external = LocalHTTPServer(('127.0.0.1', self.port), self.model())
        thread = threading.Thread(target=external.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        self.manager = LocalSimulatorManager(self.port, model_factory=self.model)
        self.manager.set_enabled(True)
        self.manager.start()
        kind, message = self.manager.events.get(timeout=5)
        self.assertEqual(kind, 'ready', message)
        self.assertIn('innym oknie', message)
        self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'grid_disconnect', 'device_id': 'wt_04_node'})
        self.manager.set_enabled(False)
        self.assertTrue(is_local_simulator(self.port))
        self.manager.set_enabled(True)
        external.shutdown()
        external.server_close()
        thread.join(2)
        self.assertTrue(wait_for(lambda: self.manager._server is not None and is_local_simulator(self.port)))
        self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'grid_disconnect', 'device_id': 'wt_04_node'})

    def test_unrelated_server_on_port_is_not_treated_as_simulator(self):
        with socket.socket() as other:
            other.bind(('127.0.0.1', self.port))
            other.listen()
            self.manager = LocalSimulatorManager(self.port, model_factory=self.model)
            self.manager.set_enabled(True)
            self.manager.start()
            kind, message = self.manager.events.get(timeout=8)
            self.assertEqual(kind, 'error', message)
            self.assertIsNone(self.manager._server)
            self.assertFalse(is_local_simulator(self.port, timeout=.1))

    def test_api_does_not_read_telemetry_from_unverified_local_service(self):
        from telemetry_api import fetch_telemetry
        with patch('telemetry_api.is_local_simulator', return_value=False), patch('telemetry_api.urlopen') as request:
            with self.assertRaisesRegex(RuntimeError, 'inny serwer'):
                fetch_telemetry(settings.LOCAL_URL)
            request.assert_not_called()

    def test_simulator_window_controls_existing_scada_server_without_stopping_it(self):
        self.manager = LocalSimulatorManager(self.port, model_factory=self.model)
        self.manager.set_enabled(True)
        self.manager.start()
        self.assertTrue(wait_for(lambda: is_local_simulator(self.port)))
        local.save_config('grid_disconnect', 'wt_01_node')
        with patch('symulator_lokalny.LocalTelemetryModel', side_effect=self.model), \
             patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
             patch('symulator_lokalny.is_local_simulator', side_effect=lambda: is_local_simulator(self.port)):
            window = LocalSimulatorApp()
            window.withdraw()
            try:
                self.assertIn('już działa', window.server_status.get())
                self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'grid_disconnect', 'device_id': 'wt_01_node'})
                self.assertTrue(window.device_tiles['wt_01_node'].scenario_tiles['grid_disconnect'].selected)
                window.device_tiles['wt_04_node'].scenario_tiles['telemetry_replay'].invoke()
                self.assertEqual({key: local.load_config()[key] for key in ('scenario', 'device_id')}, {'scenario': 'telemetry_replay', 'device_id': 'wt_04_node'})
            finally:
                window.update_idletasks()
                window.close()
        self.assertTrue(is_local_simulator(self.port))

    def test_scada_automatically_streams_restarts_and_changes_scenario(self):
        api_url = f'https://127.0.0.1:{self.port}/api/telemetry?scenario=scenariusz_7'
        broker_port = free_port()
        with patch.object(settings, 'SETTINGS', self.root / 'servers.json'), \
             patch('app.LOCAL_URL', api_url), patch('telemetry_api.LOCAL_URL', api_url), \
             patch('app.load_archived_telemetry', return_value=[]), patch('app.zapisz_zdarzenie'), \
             patch('app.MeasurementHistoryManager', side_effect=lambda: MeasurementHistoryManager(self.root / 'history')), \
             patch('app.IncidentTelemetryManager', side_effect=lambda: IncidentTelemetryManager(self.root / 'incidents')):
            settings.save_settings({'selected': 'Lokalny', 'servers': {
                'Lokalny': api_url, 'Inne API': 'http://127.0.0.1:1/api'}})
            local.save_config('normal', 'wt_01_node')
            self.manager = LocalSimulatorManager(self.port, model_factory=self.model)
            broker = LocalBroker(broker_port, data_dir=self.root / 'broker')
            window = EcoWindApp(broker=broker, local_simulator=self.manager, ml_enabled=False)
            window.withdraw()
            try:
                self.assertIn(str(window.report_history_panel), window.notebook.tabs())
                self.assertEqual(window.notebook.tab(window.report_history_panel, 'text'), 'Historia raportów')
                self.assertTrue(wait_for(lambda: len(window.api_current_ids) == len(local.DEVICES), 15, window.update), window.api_status.get())
                self.assertIn('SYMULACJA', window.api_status.get())
                self.assertTrue(wait_for(lambda: sum(len(v) for v in window.api_charts.history.samples.values()) >= 6,
                                         5, window.update))
                for device, metric in (('wt_04_node', 'wind_speed_m_s'), ('substation_gw', 'total_farm_power_mw')):
                    self.assertTrue(wait_for(lambda: len({value for _, value in window.api_charts.history.points(device, metric)}) >= 2,
                                             6, window.update), (device, metric))
                with patch('symulator_lokalny.LocalTelemetryModel', side_effect=self.model), \
                     patch('symulator_lokalny.LocalHTTPServer', side_effect=OSError('port zajęty')), \
                     patch('symulator_lokalny.is_local_simulator', side_effect=lambda: is_local_simulator(self.port)):
                    controller = LocalSimulatorApp()
                    controller.withdraw()
                    try:
                        controller.device_tiles['wt_01_node'].scenario_tiles['gearbox_overheat'].invoke()
                        controller.device_tiles['wt_04_node'].scenario_tiles['generator_overheat'].invoke()
                        controller.device_tiles['substation_gw'].scenario_tiles['communication_failure'].invoke()
                        def simultaneous():
                            records = window.api_records
                            return (records['wt_01_node']['metrics'].get('gearbox_oil_temp_c', 0) > 88 and
                                    records['wt_04_node']['metrics'].get('generator_winding_temp_c', 0) > 110 and
                                    records['substation_gw']['metrics'].get('radio_link_status') == 'OFFLINE')
                        self.assertTrue(wait_for(simultaneous, 8, window.update))
                        self.assertTrue(all(controller.device_tiles[device].scenario_tiles[scenario].selected
                                            for device, scenario in (('wt_01_node', 'gearbox_overheat'),
                                                                     ('wt_04_node', 'generator_overheat'),
                                                                     ('substation_gw', 'communication_failure'))))
                        for device in ('wt_01_node', 'wt_04_node', 'substation_gw'):
                            controller.device_tiles[device].scenario_tiles['normal'].invoke()
                        def activate(device, scenario):
                            before = window.api_records[device]['sequence_id']
                            controller.device_tiles[device].scenario_tiles[scenario].invoke()
                            def observed():
                                record = window.api_records[device]
                                metrics = record['metrics']
                                if record['sequence_id'] <= before:
                                    return False
                                if device == 'wt_01_node':
                                    checks = {
                                        'gearbox_overheat': lambda: metrics.get('gearbox_oil_temp_c', 0) > 88,
                                        'generator_overheat': lambda: metrics.get('generator_winding_temp_c', 0) > 110,
                                        'pitch_fault': lambda: metrics.get('blade_pitch_deg') == 20,
                                        'grid_disconnect': lambda: metrics.get('active_power_mw') == 0,
                                        'telemetry_replay': lambda: metrics.get('wind_speed_m_s') == 10 and metrics.get('active_power_mw', 0) > 0,
                                        'telemetry_spoof': lambda: metrics.get('wind_speed_m_s', 0) > 20,
                                        'telemetry_drop': lambda: 'wind_speed_m_s' not in metrics,
                                    }
                                else:
                                    checks = {
                                        'telemetry_replay': lambda: metrics.get('total_farm_power_mw') == self.model().baselines['substation_gw']['metrics']['total_farm_power_mw'],
                                        'telemetry_spoof': lambda: 0 < metrics.get('total_farm_power_mw', 0) < 30,
                                        'telemetry_drop': lambda: 'total_farm_power_mw' not in metrics,
                                        'failure': lambda: metrics.get('station_power_status') == 'OUTAGE',
                                        'communication_failure': lambda: metrics.get('radio_link_status') == 'OFFLINE' and metrics.get('station_power_status') == 'OK',
                                    }
                                return checks[scenario]()
                            self.assertTrue(wait_for(observed,
                                                     5, window.update), (device, scenario))
                            record = window.api_records[device]
                            self.assertEqual(record['operation_mode'], 'normal')
                            self.assertEqual(record['simulation'], {'simulated': True})
                            self.assertNotIn('is_anomaly', record)
                            self.assertNotIn('edge_ai', record)
                            self.assertNotIn('security_alert', record)
                            return record['metrics']
                        for scenario in ('gearbox_overheat', 'generator_overheat', 'pitch_fault', 'grid_disconnect',
                                         'telemetry_replay', 'telemetry_spoof', 'telemetry_drop'):
                            metrics = activate('wt_01_node', scenario)
                            if scenario == 'gearbox_overheat':
                                self.assertGreater(metrics['gearbox_oil_temp_c'], 88)
                            if scenario == 'generator_overheat':
                                self.assertGreater(metrics['generator_winding_temp_c'], 110)
                            if scenario == 'pitch_fault':
                                self.assertEqual(metrics['blade_pitch_deg'], 20)
                            if scenario == 'grid_disconnect':
                                self.assertEqual(metrics['active_power_mw'], 0)
                            if scenario == 'telemetry_replay':
                                self.assertEqual(metrics['wind_speed_m_s'], 10)
                            if scenario == 'telemetry_spoof':
                                self.assertGreater(metrics['wind_speed_m_s'], 20)
                                window.select_metric('wt_01_node', 'wind_speed_m_s')
                                self.assertTrue(window.api_charts.history.points('wt_01_node', 'wind_speed_m_s'))
                            if scenario == 'telemetry_drop':
                                self.assertNotIn('wind_speed_m_s', metrics)
                                self.assertFalse(window.api_charts.history.points('wt_01_node', 'wind_speed_m_s'))
                        for scenario in ('telemetry_replay', 'telemetry_spoof', 'telemetry_drop'):
                            metrics = activate('substation_gw', scenario)
                            if scenario == 'telemetry_replay':
                                self.assertEqual(metrics['total_farm_power_mw'], self.model().baselines['substation_gw']['metrics']['total_farm_power_mw'])
                            if scenario == 'telemetry_spoof':
                                self.assertGreater(metrics['total_farm_power_mw'], 0)
                                self.assertLess(metrics['total_farm_power_mw'], 30)
                                window.select_metric('substation_gw', 'total_farm_power_mw')
                                self.assertTrue(window.api_charts.history.points('substation_gw', 'total_farm_power_mw'))
                            if scenario == 'telemetry_drop':
                                self.assertNotIn('total_farm_power_mw', metrics)
                                self.assertNotIn('connected_turbines_online', metrics)
                                self.assertFalse(window.api_charts.history.points('substation_gw', 'total_farm_power_mw'))
                                self.assertNotIn('total_farm_power_mw', window.device_cards['substation_gw'].tiles)
                        for scenario, power_status in (('failure', 'OUTAGE'), ('communication_failure', 'OK')):
                            metrics = activate('substation_gw', scenario)
                            if scenario == 'failure':
                                self.assertEqual(metrics['total_farm_power_mw'], 0)
                            else:
                                self.assertGreater(metrics['total_farm_power_mw'], 15)
                                self.assertLess(metrics['total_farm_power_mw'], 60)
                            self.assertEqual(metrics['station_power_status'], power_status)
                            self.assertEqual(metrics['radio_link_status'], 'OFFLINE')
                        metrics = activate('wt_01_node', 'generator_overheat')
                        self.assertGreater(metrics['generator_winding_temp_c'], 100)
                        window.select_metric('wt_01_node', 'generator_winding_temp_c')
                        self.assertTrue(window.api_charts.history.points('wt_01_node', 'generator_winding_temp_c'))
                        self.assertEqual(activate('wt_01_node', 'grid_disconnect')['active_power_mw'], 0)
                    finally:
                        controller.update_idletasks()
                        controller.close()
                self.assertEqual(window.api_records['wt_01_node']['metrics']['active_power_mw'], 0)
                data = settings.load_settings()
                data['selected'] = 'Inne API'
                settings.save_settings(data)
                self.assertTrue(wait_for(lambda: not is_local_simulator(self.port, timeout=.1), 5, window.update))
                data['selected'] = 'Lokalny'
                settings.save_settings(data)
                self.assertTrue(wait_for(lambda: len(window.api_current_ids) == len(local.DEVICES), 15, window.update))
                self.assertEqual(window.api_records['wt_01_node']['operation_mode'], 'normal')
                self.assertEqual(window.api_records['wt_01_node']['metrics']['active_power_mw'], 0)
                window.close()
                self.assertFalse(is_local_simulator(self.port))
                deadline = time.monotonic() + 5
                while window.telemetry_worker.is_alive() and time.monotonic() < deadline:
                    window.update()
                    time.sleep(.01)
                paths = list((self.root / 'history').rglob('*.jsonl'))
                self.assertGreaterEqual(len(paths), len(local.DEVICES))
                self.assertTrue(all(json.loads(path.read_text(encoding='utf-8').splitlines()[0])['pomiar']['simulation']['simulated'] for path in paths))
            finally:
                if not window.closing:
                    window.close()


if __name__ == '__main__':
    unittest.main()
