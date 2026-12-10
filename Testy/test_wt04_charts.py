"""Regresja wykresu WT-04 i ukrywania wykresu stacji transformatorowej."""
import unittest
from copy import deepcopy
from datetime import timedelta
import tkinter as tk
from queue import Queue
from unittest.mock import patch

from api_charts import ApiCharts, measurement_time
from telemetry_api import load_archived_telemetry
from app import DEFAULT_URL, EcoWindApp
from lokalny_model import LocalTelemetryModel


class Wt04ChartsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.root.attributes('-alpha', 0)
        self.root.geometry('1000x700')
        self.charts = ApiCharts(self.root)
        self.charts.pack(fill='both', expand=True)
        archived = load_archived_telemetry()
        self.wt01 = next(deepcopy(item) for item in archived if item['device_id'] == 'wt_01_node')
        self.wt04 = next(deepcopy(item) for item in archived if item['device_id'] == 'wt_04_node')
        self.station = next(deepcopy(item) for item in archived if item['device_id'] == 'substation_gw')
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def test_station_is_hidden_when_seeded_and_received_live(self):
        self.charts.seed_devices([self.wt01, self.wt04, self.station])
        self.assertNotIn('substation_gw', self.charts.panels)
        self.charts.update_records([self.wt01, self.wt04, self.station])
        self.root.update()
        self.assertNotIn('substation_gw', self.charts.panels)
        self.assertIn('wt_01_node', self.charts.panels)
        self.assertIn('wt_04_node', self.charts.panels)

    def test_wt04_archive_uses_original_value_and_time_without_repeats(self):
        self.charts.seed_devices([self.wt04])
        self.root.update()
        panel = self.charts.panels['wt_04_node']
        parameter = 'wind_speed_m_s'
        expected_time = measurement_time(self.wt04['timestamp'])
        expected_value = self.wt04['metrics'][parameter]
        self.assertIn(parameter, panel.parameter_keys)
        self.assertEqual(self.charts.history.points('wt_04_node', parameter),
                         [(expected_time, expected_value)])
        self.assertIn('archiwal', panel.archive_notice.cget('text').lower())
        self.assertTrue(panel.archived_point)
        for _ in range(4):
            self.charts.update_records([self.wt01])
        self.assertEqual(self.charts.history.points('wt_04_node', parameter),
                         [(expected_time, expected_value)])
        self.assertIn('archiwal', panel.archive_notice.cget('text').lower())
        self.assertTrue(panel.archived_point)

    def test_wt04_live_replaces_archive_then_updates_and_turns_red(self):
        self.charts.seed_devices([self.wt04])
        stamp = measurement_time(self.wt04['timestamp'])
        live = deepcopy(self.wt04)
        live['timestamp'] = (stamp + timedelta(minutes=10)).isoformat()
        live['metrics']['wind_speed_m_s'] = 22.5
        live['is_anomaly'] = False
        self.charts.update_records([self.wt01, live])
        panel = self.charts.panels['wt_04_node']
        self.assertEqual(self.charts.history.points('wt_04_node', 'wind_speed_m_s'),
                         [(measurement_time(live['timestamp']), 22.5)])
        self.assertFalse(panel.archived_point)
        next_live = deepcopy(live)
        next_live['timestamp'] = (stamp + timedelta(minutes=10, seconds=1)).isoformat()
        next_live['metrics']['wind_speed_m_s'] = 23.0
        next_live['is_anomaly'] = True
        self.charts.update_records([next_live])
        self.root.update()
        self.assertEqual(self.charts.history.points('wt_04_node', 'wind_speed_m_s'),
                         [(measurement_time(live['timestamp']), 22.5),
                          (measurement_time(next_live['timestamp']), 23.0)])
        self.assertEqual(panel.color, panel.ANOMALY_COLOR)
        self.assertIn('anomali', panel.status.get().lower())
        panel.parameter_box.current(panel.parameter_keys.index('wind_speed_m_s'))
        panel.draw()
        self.assertTrue(any(panel.canvas.type(i) == 'line' and
                            panel.canvas.itemcget(i, 'fill') == panel.ANOMALY_COLOR
                            for i in panel.canvas.find_all()))

    def test_invalid_live_timestamp_preserves_wt04_archived_point(self):
        self.charts.seed_devices([self.wt04])
        expected = self.charts.history.points('wt_04_node', 'wind_speed_m_s')
        live = deepcopy(self.wt04)
        live['timestamp'] = 'invalid'
        live['metrics']['wind_speed_m_s'] = 99.9
        self.charts.update_records([live])
        self.assertEqual(self.charts.history.points('wt_04_node', 'wind_speed_m_s'), expected)
        panel = self.charts.panels['wt_04_node']
        self.assertIn('archiwal', panel.archive_notice.cget('text').lower())
        self.assertTrue(panel.archived_point)


class FullWindowLayoutTests(unittest.TestCase):
    def setUp(self):
        self.source_patch = patch('app.selected_url', return_value=DEFAULT_URL)
        self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        self.worker_patch = patch('app.IncidentTelemetryWorker')
        worker_class = self.worker_patch.start()
        worker_class.return_value.is_alive.return_value = False
        worker_class.return_value.errors = Queue()
        self.request_patch = patch.object(EcoWindApp, 'api_request')
        self.request_patch.start()
        self.addCleanup(self.worker_patch.stop)
        self.addCleanup(self.request_patch.stop)
        try:
            self.app = EcoWindApp()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.app.attributes('-alpha', 0)
        self.app.geometry('1000x650')
        self.app.update()
        self.addCleanup(self.app.close)

    def test_chart_is_hidden_and_json_has_separate_tab(self):
        charts = self.app.api_charts
        self.assertFalse(charts.winfo_ismapped())
        self.assertIn(str(self.app.json_panel), self.app.notebook.tabs())
        self.assertFalse(self.app.json_panel.winfo_ismapped())
        self.assertFalse(charts.button_frame.winfo_ismapped())
        self.assertEqual(len(self.app.device_cards), 9)
        self.assertEqual(len(self.app.json_panel.cards), 9)
        self.assertIn('archiwalny', charts.legend['wt_04_node'].cget('text').lower())
        self.app.geometry('1400x850')
        self.app.update()
        self.assertFalse(charts.winfo_ismapped())
        self.app.notebook.select(self.app.json_panel)
        self.app.update()
        self.assertTrue(self.app.json_panel.winfo_ismapped())

    def test_device_tiles_fit_at_full_hd(self):
        self.app.geometry('1920x1080')
        self.app.update()
        self.app._fit_device_grid()
        self.app.update()
        self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0))
        self.assertFalse(self.app.api_charts.winfo_ismapped())
        for card in self.app.device_cards.values():
            for tile in card.tiles.values():
                self.assertTrue(tile.winfo_ismapped())
                self.assertLessEqual(tile.winfo_rootx() + tile.winfo_width(),
                                     card.winfo_rootx() + card.winfo_width())

    def test_simulator_measurements_fit_without_scroll_at_common_sizes(self):
        model = LocalTelemetryModel(baselines=load_archived_telemetry())
        records = model.snapshot({'scenario': 'gearbox_overheat', 'device_id': 'wt_04_node'})['data']
        self.app.api_records = {record['device_id']: record for record in records}
        self.app.api_current_ids = set(self.app.api_records)
        self.app.api_charts.update_records(records)
        self.app.api_refresh_cards()
        for size in ('1000x760', '1400x850', '1920x1080'):
            with self.subTest(size=size):
                self.app.geometry(size)
                self.app.update()
                self.app._fit_device_grid()
                self.app.update()
                self.assertFalse(self.app.api_charts.winfo_ismapped())
                self.assertFalse(self.app.json_panel.winfo_ismapped())
                self.assertFalse(hasattr(self.app, 'device_status_card'))
                self.assertEqual((self.app.device_cards['substation_gw'].grid_info()['row'],
                                  self.app.device_cards['substation_gw'].grid_info()['column']), (0, 0))
                self.assertEqual((self.app.device_cards['wt_01_node'].grid_info()['row'],
                                  self.app.device_cards['wt_01_node'].grid_info()['column']), (0, 1))
                self.assertEqual((self.app.device_cards['wt_40_node'].grid_info()['row'],
                                  self.app.device_cards['wt_40_node'].grid_info()['column']), (2, 2))
                if size == '1920x1080':
                    self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0))
                for card in self.app.device_cards.values():
                    self.assertEqual(card.freshness.get(), 'AKTUALNE DANE')
                    self.assertEqual(card.device_status.get(), 'BRAK OCENY')
                    self.assertFalse(card.freshness_label.winfo_ismapped())
                    self.assertFalse(hasattr(card, 'separator_label'))
                    self.assertGreater(card.status_label.winfo_rootx(), card.title.winfo_rootx())
                    for label in (card.title, card.detail_label, card.status_label):
                        self.assertTrue(label.winfo_ismapped())
                        self.assertLessEqual(label.winfo_reqwidth(), label.winfo_width())
                        self.assertLessEqual(label.winfo_reqheight(), label.winfo_height())
                    for tile in card.tiles.values():
                        self.assertTrue(tile.winfo_ismapped(), tile.key)
                        self.assertLessEqual(tile.winfo_rootx() + tile.winfo_width(), card.winfo_rootx() + card.winfo_width())
                        self.assertLessEqual(tile.winfo_rooty() + tile.winfo_height(), card.winfo_rooty() + card.winfo_height())
                        for label in (tile.name, tile.value):
                            self.assertLessEqual(label.winfo_reqwidth(), label.winfo_width(), tile.key)
                            self.assertLessEqual(label.winfo_reqheight(), label.winfo_height(), tile.key)
                    self.assertLessEqual(card.detail_label.winfo_reqheight(), card.detail_label.winfo_height())
        self.app.device_cards['wt_04_node'].tiles['pitch_control_status']._clicked()
        self.assertEqual(self.app.selected_tiles, set())
        self.assertEqual(self.app.device_cards['wt_01_node'].tiles['grid_breaker_status'].value.cget('text'), 'Załączony')
        self.assertEqual(self.app.api_records['wt_01_node']['metrics']['grid_breaker_status'], 'CLOSED_SYNCHRONIZED')


if __name__ == '__main__':
    unittest.main()
