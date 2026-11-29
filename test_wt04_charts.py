"""Regresja wykresu WT-04 i ukrywania wykresu stacji transformatorowej."""
import unittest
from copy import deepcopy
from datetime import timedelta
import tkinter as tk
from queue import Queue
from unittest.mock import patch

from api_charts import ApiCharts, measurement_time
from telemetry_api import load_archived_telemetry
from app import EcoWindApp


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

    def test_chart_and_json_are_aligned_below_device_cards(self):
        charts = self.app.api_charts
        self.assertTrue(charts.winfo_ismapped())
        self.assertGreater(charts.winfo_rooty(), self.app.tiles_canvas.winfo_rooty())
        self.assertGreaterEqual(charts.canvas.winfo_height(), 60)
        json_card = self.app.api_json.master.master
        self.assertEqual(charts.winfo_rooty(), json_card.winfo_rooty())
        self.assertEqual(charts.winfo_height(), json_card.winfo_height())
        self.assertGreater(charts.winfo_width(), json_card.winfo_width())
        self.assertGreaterEqual(json_card.winfo_width(), 290)
        self.assertFalse(charts.button_frame.winfo_ismapped())
        self.assertEqual(len(self.app.device_cards), 3)
        self.assertIn('archiwalny', charts.legend['wt_04_node'].cget('text').lower())
        height = charts.canvas.winfo_height()
        self.app.geometry('1400x850')
        self.app.update()
        self.assertGreater(charts.canvas.winfo_height(), height)

    def test_device_tiles_and_chart_fit_at_full_hd(self):
        self.app.geometry('1920x1080')
        self.app.update()
        self.assertEqual(self.app.tiles_canvas.yview(), (0.0, 1.0))
        self.assertGreaterEqual(self.app.api_charts.canvas.winfo_height(), 60)
        for card in self.app.device_cards.values():
            for tile in card.tiles.values():
                self.assertTrue(tile.winfo_ismapped())
                self.assertLessEqual(tile.winfo_rootx() + tile.winfo_width(),
                                     card.winfo_rootx() + card.winfo_width())


if __name__ == '__main__':
    unittest.main()
