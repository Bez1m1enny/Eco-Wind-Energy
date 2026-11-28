"""Przepływ odpowiedzi HTTP przez okno aplikacji do wykresu WT-04."""

import io
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from queue import Queue
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from api_charts import measurement_time
from app import EcoWindApp


class Wt04ApiIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 28, 12, 0, 1, tzinfo=timezone.utc)
        self.clock = patch('api_charts.utc_now', return_value=self.now).start()
        self.wt01 = self.record('wt_01_node', '2026-11-28T12:00:00+00:00', 8.0)
        self.archive = self.record('wt_04_node', '2026-11-28T11:00:00+00:00', 5.0)
        self.station = {'device_id': 'substation_gw', 'device_name': 'Stacja',
                        'timestamp': '2026-11-28T11:00:00+00:00', 'is_anomaly': False,
                        'metrics': {'total_farm_power_mw': 100, 'connected_turbines_online': 40}}
        self.worker = Mock()
        self.worker.errors = Queue()
        self.worker.is_alive.return_value = False
        self.logger = patch('app.zapisz_zdarzenie').start()
        self.addCleanup(patch.stopall)
        patch('app.IncidentTelemetryManager').start()
        patch('app.IncidentTelemetryWorker', return_value=self.worker).start()
        patch('app.load_archived_telemetry', return_value=[self.wt01, self.archive, self.station]).start()
        # Nie pozwól konstruktorowi na prawdziwe żądanie HTTP; kolejne
        # wywołania api_request wykonują prawdziwy kod aplikacji.
        try:
            with patch.object(EcoWindApp, 'api_request'):
                self.window = EcoWindApp()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.window.withdraw()
        self.addCleanup(self.window.close)

    @staticmethod
    def record(device_id, timestamp, wind, anomaly=False):
        return {'device_id': device_id, 'device_name': device_id,
                'timestamp': timestamp, 'is_anomaly': anomaly,
                'metrics': {'wind_speed_m_s': wind}}

    def receive(self, records=None, error=None):
        payload = {'status': 'ok', 'scenario_id': 'scenariusz_7',
                   'generated_at': '2026-11-28T12:00:01+00:00',
                   'data': self.wt01, 'devices': records}
        response = io.BytesIO(json.dumps(payload).encode())
        with patch('telemetry_api.urlopen', side_effect=error,
                   return_value=response):
            self.window.api_request()
            # Dopiero po zakończeniu wątku zwalniamy mock HTTP.
            result = self.window.api_results.get(timeout=3)
        self.window.api_results.put(result)
        self.window.after_cancel(self.window.api_poll_timer)
        self.window.poll_api()

    def test_live_wt04_updates_anomaly_and_is_hidden_after_error(self):
        charts = self.window.api_charts
        self.assertEqual(charts.history.points('wt_04_node', 'wind_speed_m_s'), [])
        live = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 11.1)
        self.receive([self.wt01, live])
        expected = [(measurement_time(live['timestamp']), 11.1)]
        self.assertEqual(charts.history.points('wt_04_node', 'wind_speed_m_s'), expected)
        self.assertIn('wt_04_node', self.window.api_current_ids)

        next_live = deepcopy(live)
        next_live.update(timestamp='2026-11-28T12:00:01+00:00', is_anomaly=True)
        next_live['metrics']['wind_speed_m_s'] = 13.2
        self.receive([self.wt01, next_live])
        expected.append((measurement_time(next_live['timestamp']), 13.2))
        self.assertEqual(charts.history.points('wt_04_node', 'wind_speed_m_s'), expected)
        self.assertIn('ANOMALIA', charts.legend['wt_04_node'].cget('text'))
        self.logger.assert_called_once()

        self.receive(error=URLError('timeout testowy'))
        self.assertEqual(charts.history.points('wt_04_node', 'wind_speed_m_s'), [])
        self.assertIn('ANOMALIA', charts.legend['wt_04_node'].cget('text'))
        self.assertIn('nieaktualny', charts.legend['wt_04_node'].cget('text').lower())
        self.worker.record_error.assert_called_once()

    def test_missing_wt04_does_not_create_live_data(self):
        charts = self.window.api_charts
        self.receive([self.wt01])
        self.assertEqual(charts.history.points('wt_04_node', 'wind_speed_m_s'), [])
        self.assertNotIn('wt_04_node', self.window.api_current_ids)
        self.assertIn('nieaktualny', charts.legend['wt_04_node'].cget('text').lower())

    def test_live_series_disappear_when_missing_invalid_or_api_fails(self):
        charts = self.window.api_charts
        canvas = charts.canvas
        self.window.deiconify()
        self.receive([self.wt01])
        self.window.update()
        self.assertTrue(canvas.find_withtag('wt_01_node'))
        self.assertFalse(canvas.find_withtag('wt_04_node'))
        live = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 11)
        self.receive([self.wt01, live])
        self.assertTrue(canvas.find_withtag('wt_01_node'))
        self.assertTrue(canvas.find_withtag('wt_04_node'))
        invalid = self.record('wt_04_node', 'invalid', 99)
        self.receive([self.wt01, invalid])
        self.assertFalse(canvas.find_withtag('wt_04_node'))
        self.assertIn('brak poprawnego pomiaru', charts.legend['wt_04_node'].cget('text').lower())
        self.receive([self.wt01, live])
        self.assertTrue(canvas.find_withtag('wt_04_node'))
        self.receive([self.wt01])
        self.assertFalse(canvas.find_withtag('wt_04_node'))
        self.assertTrue(canvas.find_withtag('wt_01_node'))
        self.receive([self.wt01, live])
        self.assertEqual(len(charts.history.points('wt_04_node', 'wind_speed_m_s')), 1)
        self.receive(error=URLError('timeout'))
        self.assertFalse(canvas.find_withtag('wt_01_node'))
        self.assertFalse(canvas.find_withtag('wt_04_node'))

    def test_station_buttons_select_parameter_and_show_only_live_data(self):
        self.window.deiconify()
        chart = self.window.substation_chart
        self.window.update()
        self.assertEqual(set(chart.parameter_buttons), {'total_farm_power_mw', 'connected_turbines_online'})
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))
        self.assertIn('archiwalny', chart.legend['substation_gw'].cget('text'))
        live = deepcopy(self.station)
        live['timestamp'] = '2026-11-28T12:00:00+00:00'
        self.receive([self.wt01, live])
        self.window.update()
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        chart.parameter_buttons['connected_turbines_online'].invoke()
        self.assertEqual(chart.selected_parameter.get(), 'connected_turbines_online')
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.receive([self.wt01])
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))
        self.receive([self.wt01, live])
        self.assertEqual(chart.selected_parameter.get(), 'connected_turbines_online')
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.receive(error=URLError('timeout'))
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))

    def test_turbine_buttons_select_numeric_boolean_and_text_parameters(self):
        self.window.deiconify()
        wt01 = deepcopy(self.wt01)
        wt04 = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 9)
        wt01['metrics'].update(test_flag=False, test_status='CLOSED')
        wt04['metrics'].update(test_flag=True, test_status='OPEN')
        self.receive([wt01, wt04])
        self.window.update()
        charts = self.window.api_charts
        for key in ('wind_speed_m_s', 'test_flag', 'test_status'):
            charts.parameter_buttons[key].invoke()
            self.assertEqual(charts.selected_parameter.get(), key)
            self.assertTrue(charts.canvas.find_withtag('wt_01_node'))
            self.assertTrue(charts.canvas.find_withtag('wt_04_node'))
        self.receive([wt01])
        for key in ('wind_speed_m_s', 'test_flag', 'test_status'):
            charts.parameter_buttons[key].invoke()
            self.assertFalse(charts.canvas.find_withtag('wt_04_node'))
            self.assertTrue(charts.canvas.find_withtag('wt_01_node'))

    def test_excluded_turbine_parameters_remain_in_details_and_station_chart(self):
        excluded = {'cabinet_door_open', 'grid_breaker_status',
                    'raw_vibration_suppressed_for_bandwidth'}
        wt01 = deepcopy(self.wt01)
        wt01['metrics'].update(cabinet_door_open=True, grid_breaker_status='CLOSED',
                               raw_vibration_suppressed_for_bandwidth=True)
        station = deepcopy(self.station)
        station['timestamp'] = wt01['timestamp']
        station['metrics']['cabinet_door_open'] = False
        self.receive([wt01, station])
        self.assertTrue(excluded.isdisjoint(self.window.api_charts.parameter_buttons))
        self.assertTrue(excluded.issubset(self.window.api_records['wt_01_node']['metrics']))
        self.assertIn('cabinet_door_open', self.window.substation_chart.parameter_buttons)
        self.window.api_table.selection_set('wt_01_node')
        self.window.api_detail()
        details = [self.window.api_metrics.item(i, 'values')[0]
                   for i in self.window.api_metrics.get_children()]
        self.assertIn('Otwarte drzwi szafy', details)
        self.assertIn('Stan wyłącznika sieciowego', details)
        self.assertIn('Surowe drgania pominięte', details)

    def test_rolling_20_second_window_moves_and_discards_old_points_on_both_charts(self):
        self.window.deiconify()
        old = self.record('wt_01_node', '2026-11-28T11:59:42+00:00', 6)
        station = deepcopy(self.station)
        station['timestamp'] = old['timestamp']
        self.receive([old, station])
        station['timestamp'] = '2026-11-28T12:00:00+00:00'
        self.receive([self.wt01, station])
        self.window.update()
        for chart, key in ((self.window.api_charts, 'wt_01_node'),
                           (self.window.substation_chart, 'substation_gw')):
            self.assertEqual(len(chart.history.samples[key]), 2)
            self.assertTrue(chart.canvas.find_withtag(key))
        self.clock.return_value = self.now + timedelta(seconds=2)
        self.window.after(650, self.window.quit)
        self.window.mainloop()
        for chart, key in ((self.window.api_charts, 'wt_01_node'),
                           (self.window.substation_chart, 'substation_gw')):
            self.assertEqual(len(chart.history.samples[key]), 1)
            self.assertTrue(chart.canvas.find_withtag(key))
            texts = [chart.canvas.itemcget(item, 'text') for item in chart.canvas.find_all()
                     if chart.canvas.type(item) == 'text']
            self.assertIn('12:00:03', texts)
            self.assertIn('11:59:43', texts)
        self.clock.return_value = self.now + timedelta(seconds=21)
        for chart, key in ((self.window.api_charts, 'wt_01_node'),
                           (self.window.substation_chart, 'substation_gw')):
            chart.draw()
            self.assertEqual(len(chart.history.samples[key]), 0)
            self.assertFalse(chart.canvas.find_withtag(key))


if __name__ == '__main__':
    unittest.main()
