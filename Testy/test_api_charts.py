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
        wt01['is_anomaly'] = wt02['is_anomaly'] = False
        self.charts.update_records([wt01, wt02])
        panel1 = self.charts.panels['wt_01']
        panel2 = self.charts.panels['wt_02']
        panel2.parameter_box.current(panel2.parameter_keys.index('wind'))
        panel2.draw()
        self.notebook.select(self.other)
        self.root.update()
        new_wt02 = record('wt_02', timestamp='2026-11-28T12:00:01Z', power=3)
        new_wt02['is_anomaly'] = False
        self.charts.update_records([new_wt02, wt01])
        self.assertIs(self.charts.panels['wt_01'], panel1)
        self.assertEqual(panel2._selected_parameter(), 'wind')
        self.notebook.select(self.charts)
        self.root.update()
        self.assertTrue(any(panel2.canvas.type(i) == 'oval'
                            for i in panel2.canvas.find_all()))
        new_wt02['metrics']['wind'] = 6
        self.charts.update_records([new_wt02, wt01])
        self.assertEqual(panel2._selected_parameter(), 'wind')
        self.assertTrue(any(panel2.canvas.type(i) == 'line' and
                            panel2.canvas.itemcget(i, 'fill') == '#16837b'
                            for i in panel2.canvas.find_all()))

    def test_empty_response_shows_message(self):
        self.charts.update_records([])
        self.root.update()
        self.assertEqual(self.charts.panels, {})
        self.assertEqual(self.charts.empty_label.cget('text'), 'Brak danych do wykreślenia')

    def test_extreme_values_and_valid_times_can_be_drawn(self):
        first = record(timestamp='0001-01-01T00:00:00+00:00', wind=1e308)
        second = record(timestamp='9999-01-01T00:00:00+00:00', wind=-1e308)
        first['is_anomaly'] = second['is_anomaly'] = False
        self.charts.update_records([first])
        self.charts.update_records([second])
        self.root.update()
        canvas = self.charts.panels['wt_01'].canvas
        self.assertTrue(any(canvas.type(i) == 'line' and
                            canvas.itemcget(i, 'fill') == '#16837b'
                            for i in canvas.find_all()))

    def test_each_device_has_independent_anomaly_color_and_state(self):
        a, b = record('a', wind=1), record('b', wind=2)
        a['is_anomaly'], b['is_anomaly'] = True, False
        self.charts.update_records([a, b])
        self.root.update()
        red, green = self.charts.panels['a'], self.charts.panels['b']
        self.assertEqual(red.color, '#c62828')
        self.assertEqual(green.color, '#16837b')
        self.assertEqual(red.status.get(), 'Anomalia')
        self.assertTrue(any(red.canvas.type(i) == 'oval' and
                            red.canvas.itemcget(i, 'fill') == '#c62828'
                            for i in red.canvas.find_all()))
        self.charts.mark_unavailable()
        self.assertEqual(red.color, '#c62828')
        self.assertIn('nieaktualne', red.status.get())
        self.assertNotEqual(green.color, green.NORMAL_COLOR)
        self.assertIn('nieaktualne', green.status.get())
        del a['is_anomaly']
        self.charts.update_records([a])
        self.assertEqual(red.color, '#c62828')
        self.assertIn('nieznany', red.status.get())
        self.assertIn('nieaktualne', green.status.get())
        a['is_anomaly'] = False
        self.charts.update_records([a, b])
        self.assertEqual(red.color, '#16837b')
        self.assertEqual(red.status.get(), 'Brak anomalii')

    def test_seeded_devices_have_no_archived_points_or_confirmed_status(self):
        archived = record('a', wind=12)
        archived['is_anomaly'] = True
        self.charts.seed_devices([archived])
        panel = self.charts.panels['a']
        self.assertEqual(self.charts.history.samples, {})
        self.assertIn('nieaktualne', panel.status.get())
        self.assertEqual(panel.color, panel.UNKNOWN_COLOR)
        self.root.update()
        self.assertTrue(any(panel.canvas.itemcget(i, 'text') == 'Brak danych do wykreślenia'
                            for i in panel.canvas.find_all() if panel.canvas.type(i) == 'text'))
        archived['is_anomaly'] = False
        self.charts.update_records([archived])
        self.charts.seed_devices([archived])
        self.assertEqual(panel.status.get(), 'Brak anomalii')
        self.assertEqual(len(self.charts.history.samples['a']), 1)

    def test_disappearing_device_retains_history_and_color_until_confirmed(self):
        anomalous, normal = record('a', wind=1), record('b', wind=2)
        anomalous['is_anomaly'], normal['is_anomaly'] = True, False
        self.charts.update_records([anomalous, normal])
        self.charts.update_records([normal])
        panel = self.charts.panels['a']
        self.assertIn('nieaktualne', panel.status.get())
        self.assertEqual(panel.color, panel.ANOMALY_COLOR)
        self.assertEqual(len(self.charts.history.samples['a']), 1)
        self.charts.update_records([])
        self.assertEqual(panel.color, panel.ANOMALY_COLOR)
        self.assertEqual(len(self.charts.panels), 2)

    def test_device_parameters_are_independent(self):
        self.charts.update_records([record('a', power=1, wind=2),
                                    record('b', power=3, wind=4)])
        a, b = self.charts.panels['a'], self.charts.panels['b']
        a.parameter_box.current(a.parameter_keys.index('wind'))
        b.parameter_box.current(b.parameter_keys.index('power'))
        self.charts.update_records([record('a', power=3), record('b', wind=5)])
        self.assertEqual(a._selected_parameter(), 'wind')
        self.assertEqual(b._selected_parameter(), 'power')

    def test_mousewheel_scrolls_charts_without_global_or_combobox_binding(self):
        self.charts.update_records([record(f'device_{i:02}', wind=i) for i in range(8)])
        self.root.update()
        panel = self.charts.panels['device_00']
        before = self.charts.scroll_canvas.yview()[0]
        panel.canvas.event_generate('<MouseWheel>', delta=-120)
        self.root.update()
        self.assertGreater(self.charts.scroll_canvas.yview()[0], before)
        self.assertEqual(panel.parameter_box.bind('<MouseWheel>'), '')
        self.assertEqual(self.root.bind('<MouseWheel>'), '')


if __name__ == '__main__':
    unittest.main()
