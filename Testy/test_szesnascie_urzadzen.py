"""Integracja ośmiu turbin, stacji, siatki i osobnych kart JSON."""
from datetime import datetime, timezone
import json
from queue import Queue
import tkinter as tk
import unittest
from unittest.mock import patch

from app import EcoWindApp
from devices import DEVICE_ORDER, DEVICES, TURBINES, TURBINE_NUMBERS
from lokalny_model import LocalTelemetryModel
from ml_detector import HybridTelemetryAnalyzer
from telemetry_api import load_archived_telemetry
from telemetry_settings import DEFAULT_URL


class FleetModelTests(unittest.TestCase):
    def test_nine_unique_devices_and_station_power(self):
        clock = [0.0]
        model = LocalTelemetryModel(clock=lambda: clock[0],
                                    utcnow=lambda: datetime(2026, 12, 4, tzinfo=timezone.utc))
        normal = model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})
        records = {record['device_id']: record for record in normal['data']}
        self.assertEqual(len(TURBINES), 8)
        self.assertEqual(TURBINE_NUMBERS, (1, 4, 9, 13, 18, 24, 33, 40))
        self.assertEqual(set(records), set(DEVICE_ORDER))
        self.assertEqual(DEVICE_ORDER[:2], ('substation_gw', 'wt_01_node'))
        self.assertEqual(DEVICE_ORDER[-1], 'wt_40_node')
        self.assertEqual(len({records[key]['mqtt_topic'] for key in TURBINES}), 8)
        station = records['substation_gw']['metrics']
        self.assertEqual(station['connected_turbines_online'], 8)
        self.assertAlmostEqual(station['total_farm_power_mw'],
                               sum(records[key]['metrics']['active_power_mw'] for key in TURBINES), places=3)
        fault = model.snapshot({'scenario': 'generator_overheat', 'device_id': 'wt_40_node'})
        affected = {record['device_id']: record for record in fault['data']}
        self.assertGreater(affected['wt_40_node']['metrics']['generator_winding_temp_c'], 110)
        self.assertEqual(affected['wt_09_node'], records['wt_09_node'])
        self.assertLess(affected['substation_gw']['metrics']['total_farm_power_mw'], station['total_farm_power_mw'])
        self.assertTrue(all(item['operation_mode'] == 'normal' and 'is_anomaly' not in item for item in affected.values()))
        clock[0] = 4.0
        later = {record['device_id']: record for record in model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data']}
        self.assertNotEqual(later['wt_40_node']['metrics']['wind_speed_m_s'], records['wt_40_node']['metrics']['wind_speed_m_s'])


class FleetViewTests(unittest.TestCase):
    def setUp(self):
        patch('app.selected_url', return_value=DEFAULT_URL).start()
        patch('app.load_archived_telemetry', return_value=load_archived_telemetry()).start()
        worker = patch('app.IncidentTelemetryWorker').start().return_value
        worker.errors = Queue()
        worker.is_alive.return_value = False
        patch.object(EcoWindApp, 'api_request').start()
        self.addCleanup(patch.stopall)
        try:
            self.app = EcoWindApp(ml_enabled=False)
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.app.attributes('-alpha', 0)
        self.app.geometry('1920x1080')
        self.app.update()
        self.addCleanup(self.app.close)

    def test_grid_and_json_show_missing_devices_without_inventing_telemetry(self):
        self.assertEqual(set(self.app.device_cards), set(DEVICE_ORDER))
        self.assertEqual(set(self.app.json_panel.cards), set(DEVICE_ORDER))
        self.assertNotIn('wt_40_node', self.app.api_records)
        self.assertEqual(self.app.device_cards['wt_40_node'].freshness.get(), 'BRAK DANYCH')
        json_card = self.app.json_panel.cards['wt_40_node']
        self.assertEqual(json_card.freshness.get(), 'BRAK DANYCH')
        self.assertEqual(json.loads(json_card.text.get('1.0', 'end')), {})
        for index, device_id in enumerate(DEVICE_ORDER):
            for card in (self.app.device_cards[device_id], self.app.json_panel.cards[device_id]):
                self.assertEqual((card.grid_info()['row'], card.grid_info()['column']), divmod(index, 3))

    def test_json_cards_live_updates_without_chart_in_telemetry_tab(self):
        model = LocalTelemetryModel()
        records = model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data']
        self.app.api_records = {item['device_id']: item for item in records}
        self.app.api_current_ids = set(self.app.api_records)
        for record in records:
            self.app.api_charts.register_device(record['device_id'], DEVICES[record['device_id']])
        self.app.api_charts.update_records(records)
        self.app.api_refresh_cards()
        self.app.update()
        self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0))
        self.assertFalse(self.app.api_charts.winfo_ismapped())
        self.assertFalse(self.app.device_cards['wt_09_node'].tiles['wind_speed_m_s'].bind('<Button-1>'))
        self.assertEqual(self.app.selected_tiles, set())
        self.app.notebook.select(self.app.json_panel)
        self.app.update()
        for device_id in DEVICE_ORDER:
            card = self.app.json_panel.cards[device_id]
            self.assertEqual(card.freshness.get(), 'AKTUALNE')
            self.assertEqual(json.loads(card.text.get('1.0', 'end'))['device_id'], device_id)
        self.app.api_records['wt_40_node']['metrics']['wind_speed_m_s'] = 19.25
        self.app.api_refresh_cards()
        self.assertEqual(json.loads(self.app.json_panel.cards['wt_40_node'].text.get('1.0', 'end'))['metrics']['wind_speed_m_s'], 19.25)
        self.app.api_current_ids.remove('wt_40_node')
        self.app.api_refresh_cards()
        self.assertEqual(self.app.json_panel.cards['wt_40_node'].freshness.get(), 'ARCHIWALNE')

    def test_full_hd_grid_fits_with_ml_results(self):
        model = LocalTelemetryModel()
        analyzer = HybridTelemetryAnalyzer.load_default()
        payload = analyzer.analyze_payload(model.snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'}))
        self.app.api_records = {item['device_id']: item for item in payload['data']}
        self.app.api_current_ids = set(self.app.api_records)
        self.app.api_refresh_cards()
        self.app.update()
        self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0))
        self.assertFalse(self.app.api_charts.winfo_ismapped())
        card = self.app.device_cards['wt_01_node']
        self.assertFalse(card.compact)
        self.assertEqual(self.app.tiles_canvas.winfo_height(), self.app.tiles_container.winfo_height())
        self.assertGreater(card.winfo_height(), 150)
        self.assertGreater(self.app.device_cards['wt_40_node'].winfo_rooty(), card.winfo_rooty())

    def test_json_cards_fill_the_tab_and_resize_with_the_window(self):
        records = LocalTelemetryModel().snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'})['data']
        self.app.api_records = {item['device_id']: item for item in records}
        self.app.api_current_ids = set(self.app.api_records)
        self.app.api_refresh_cards()
        self.app.notebook.select(self.app.json_panel)
        heights = []
        for size in ('1024x728', '1366x728', '1920x1080', '1024x728'):
            self.app.geometry(size)
            self.app.update()
            panel = self.app.json_panel
            self.assertEqual(panel.canvas.yview(), (0.0, 1.0))
            self.assertEqual(panel.grid_frame.winfo_width(), panel.canvas.winfo_width())
            self.assertEqual(panel.grid_frame.winfo_height(), panel.canvas.winfo_height())
            cards = [panel.cards[key] for key in DEVICE_ORDER]
            self.assertLessEqual(max(card.winfo_height() for card in cards) - min(card.winfo_height() for card in cards), 1)
            self.assertGreater(cards[0].text.winfo_height(), 100)
            self.assertEqual(cards[-1].winfo_rooty() + cards[-1].winfo_height(),
                             panel.canvas.winfo_rooty() + panel.canvas.winfo_height() - 3)
            heights.append(cards[0].text.winfo_height())
        self.assertGreater(heights[2], heights[0])
        self.assertEqual(heights[3], heights[0])

    def test_nine_cards_fit_at_small_window_with_ml_results(self):
        analyzer = HybridTelemetryAnalyzer.load_default()
        payload = analyzer.analyze_payload(LocalTelemetryModel().snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'}))
        self.app.api_records = {item['device_id']: item for item in payload['data']}
        self.app.api_current_ids = set(self.app.api_records)
        self.app.api_refresh_cards()
        for size in ('1024x728', '1366x728', '1920x1080', '1024x728'):
            self.app.geometry(size)
            self.app.update()
            self.app._fit_device_grid()
            self.app.update()
            self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0), size)

    def test_metric_tiles_fill_card_after_resize_and_metric_removal(self):
        analyzer = HybridTelemetryAnalyzer.load_default()
        payload = analyzer.analyze_payload(LocalTelemetryModel().snapshot({'scenario': 'normal', 'device_id': 'wt_01_node'}))
        self.app.api_records = {item['device_id']: item for item in payload['data']}
        self.app.api_current_ids = set(self.app.api_records)
        self.app.api_refresh_cards()
        for size in ('1024x728', '1920x1080'):
            self.app.geometry(size)
            self.app.update()
            for device in ('wt_01_node', 'substation_gw'):
                card = self.app.device_cards[device]
                grid = card.grid_frame
                tiles = list(card.tiles.values())
                last = tiles[-1]
                self.assertEqual(last.winfo_rootx() + last.winfo_width(), grid.winfo_rootx() + grid.winfo_width() - 1)
                self.assertGreaterEqual(last.winfo_rooty() + last.winfo_height(), grid.winfo_rooty() + grid.winfo_height() - 1)
                self.assertGreater(last.winfo_height(), 10)
        # Po utracie parametrów nie zostają puste wiersze ani wymyślone wartości.
        self.app.api_records['substation_gw']['metrics'] = {'total_farm_power_mw': 24.0}
        self.app.api_refresh_cards()
        self.app.update()
        card = self.app.device_cards['substation_gw']
        self.assertEqual(list(card.tiles), ['total_farm_power_mw'])
        tile = card.tiles['total_farm_power_mw']
        self.assertEqual(tile.grid_info()['columnspan'], 6)
        self.assertGreaterEqual(tile.winfo_height(), card.grid_frame.winfo_height() - 2)


if __name__ == '__main__':
    unittest.main()
