import unittest
from datetime import datetime, timedelta, timezone
import tkinter as tk
from tkinter import ttk

from api_charts import ApiCharts, ApiHistory, measurement_time


def record(device_id='wt_01', timestamp='2026-11-28T12:00:00+00:00', **metrics):
    return {'device_id': device_id, 'device_name': device_id,
            'timestamp': timestamp, 'metrics': metrics}


class ApiHistoryTests(unittest.TestCase):
    def test_history_is_limited_per_device(self):
        history = ApiHistory()
        start = datetime(2026, 11, 28, tzinfo=timezone.utc)
        for i in range(605):
            history.update_records([record(timestamp=(start + timedelta(seconds=i)).isoformat(), wind=i)])
        history.update_records([record(device_id='wt_02', power=3)])
        self.assertEqual(len(history.samples['wt_01']), 600)
        self.assertEqual(history.points('wt_01', 'wind')[0][1], 5)
        self.assertEqual(len(history.samples['wt_02']), 1)

    def test_missing_parameter_and_invalid_time_never_add_points(self):
        history = ApiHistory()
        history.update_records([record(wind=12, power=2)])
        history.update_records([record(timestamp='2026-11-28T12:00:01Z', power=3)])
        history.update_records([record(timestamp='bad', wind=99)])
        history.update_records([record(timestamp=None, wind=99)])
        history.update_records([record(timestamp='2026-11-28T12:00:02', wind=99)])
        self.assertEqual([value for _, value in history.points('wt_01', 'wind')], [12])
        self.assertEqual([value for _, value in history.points('wt_01', 'power')], [2, 3])
        self.assertEqual(history.parameters('wt_01'), ['power', 'wind'])

    def test_only_finite_numeric_metrics_are_available(self):
        history = ApiHistory()
        history.update_records([record(wind=1.5, flag=True, state='OK', missing=None,
                                       nan=float('nan'), inf=float('inf'),
                                       negative_inf=float('-inf'))])
        self.assertEqual(history.parameters('wt_01'), ['wind'])
        self.assertEqual(history.points('wt_01', 'wind')[0][1], 1.5)

    def test_timestamp_timezone_and_chronological_order(self):
        history = ApiHistory()
        history.update_records([record(timestamp='2026-11-28T13:00:02+01:00', wind=2)])
        history.update_records([record(timestamp='2026-11-28T12:00:01Z', wind=1)])
        points = history.points('wt_01', 'wind')
        self.assertEqual([value for _, value in points], [1, 2])
        self.assertEqual(points[1][0], datetime(2026, 11, 28, 12, 0, 2, tzinfo=timezone.utc))
        self.assertIsNone(measurement_time('2026-11-28T12:00:00'))

    def test_current_devices_follow_responses_and_old_history_survives(self):
        history = ApiHistory()
        history.update_records([record(wind=2)])
        history.update_records([])
        self.assertEqual(history.devices, {})
        self.assertEqual(len(history.points('wt_01', 'wind')), 1)
        history.update_records([record(device_id='wt_02', power=4)])
        self.assertEqual(set(history.devices), {'wt_02'})
        history.update_records([record(wind=3)])
        self.assertEqual([value for _, value in history.points('wt_01', 'wind')], [2, 3])


class ApiChartsGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.root.attributes('-alpha', 0)
        self.root.geometry('1000x700')
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill='both', expand=True)
        self.other = ttk.Frame(self.notebook)
        self.charts = ApiCharts(self.notebook)
        self.notebook.add(self.other, text='API')
        self.notebook.add(self.charts, text='Wykresy')
        self.notebook.select(self.charts)
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def test_selection_is_preserved_and_graph_survives_tab_change(self):
        wt01 = record('wt_01', wind=4, power=1)
        wt02 = record('wt_02', wind=5, power=2)
        self.charts.update_records([wt01, wt02])
        self.charts.device_box.current(self.charts.device_ids.index('wt_02'))
        self.charts._device_changed()
        self.charts.parameter_box.current(self.charts.parameter_keys.index('wind'))
        self.charts._draw()
        self.notebook.select(self.other)
        self.root.update()
        new_wt02 = record('wt_02', timestamp='2026-11-28T12:00:01Z', power=3)
        self.charts.update_records([new_wt02, wt01])
        self.assertEqual(self.charts._selected_device(), 'wt_02')
        self.assertEqual(self.charts._selected_parameter(), 'wind')
        self.notebook.select(self.charts)
        self.root.update()
        self.assertTrue(any(self.charts.canvas.type(i) == 'oval'
                            for i in self.charts.canvas.find_all()))
        new_wt02['metrics']['wind'] = 6
        self.charts.update_records([new_wt02, wt01])
        self.assertEqual(self.charts._selected_parameter(), 'wind')
        self.assertTrue(any(self.charts.canvas.type(i) == 'line' and
                            self.charts.canvas.itemcget(i, 'fill') == '#16837b'
                            for i in self.charts.canvas.find_all()))

    def test_empty_response_shows_message(self):
        self.charts.update_records([])
        self.root.update()
        self.assertEqual(self.charts.device_ids, [])
        self.assertTrue(any(self.charts.canvas.itemcget(i, 'text') == 'Brak danych do wykreślenia'
                            for i in self.charts.canvas.find_all()
                            if self.charts.canvas.type(i) == 'text'))

    def test_extreme_values_and_valid_times_can_be_drawn(self):
        self.charts.update_records([record(timestamp='0001-01-01T00:00:00+00:00', wind=1e308)])
        self.charts.update_records([record(timestamp='9999-01-01T00:00:00+00:00', wind=-1e308)])
        self.root.update()
        self.assertTrue(any(self.charts.canvas.type(i) == 'line' and
                            self.charts.canvas.itemcget(i, 'fill') == '#16837b'
                            for i in self.charts.canvas.find_all()))


if __name__ == '__main__':
    unittest.main()
