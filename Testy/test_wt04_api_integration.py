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
from app import DEFAULT_URL, EcoWindApp
from telemetry_tiles import DeviceCard


class Wt04ApiIntegrationTests(unittest.TestCase):
    def setUp(self):
        patch('app.selected_url', return_value=DEFAULT_URL).start()
        patch('telemetry_api.selected_url', return_value=DEFAULT_URL).start()
        self.now = datetime(2026, 11, 28, 12, 0, 1, tzinfo=timezone.utc)
        self.clock = patch('api_charts.utc_now', return_value=self.now).start()
        self.animation = patch('api_charts.animation_time', return_value=100.0).start()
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
        # Testy historycznego komponentu wykresu uruchamiają go wyłącznie w tym
        # teście; w rzeczywistym widoku telemetrii jest on ukryty.
        def chart_card(*args, **kwargs):
            kwargs['metric_selectable'] = True
            return DeviceCard(*args, **kwargs)
        patch('app.DeviceCard', side_effect=chart_card).start()
        # Nie pozwól konstruktorowi na prawdziwe żądanie HTTP; kolejne
        # wywołania api_request wykonują prawdziwy kod aplikacji.
        try:
            with patch.object(EcoWindApp, 'api_request'):
                self.window = EcoWindApp()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.window.after_cancel(self.window.api_timer)
        self.window.api_timer = None
        self.window.api_charts.pack(side='bottom', fill='both', expand=True, before=self.window.tiles_container)
        self.window.api_charts._tick()
        self.window.update()
        self.window.select_metric('wt_01_node', 'wind_speed_m_s')
        self.window.withdraw()
        self.addCleanup(self.window.close)
        self.addCleanup(self.window.api_charts.destroy)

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

    def test_selecting_archived_wt04_never_shows_wt01_or_an_archived_line(self):
        self.window.deiconify()
        self.receive([self.wt01])
        self.window.update()
        chart = self.window.api_charts
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.window.device_cards['wt_01_node'].tiles['wind_speed_m_s']._clicked()
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.assertEqual(self.window.selected_device, 'wt_04_node')
        self.assertEqual(self.window.device_cards['wt_04_node'].freshness.get(), 'DANE ARCHIWALNE')
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))
        texts = [chart.canvas.itemcget(item, 'text') for item in chart.canvas.find_all()
                 if chart.canvas.type(item) == 'text']
        self.assertIn('Brak aktualnych danych: WT-04', texts)

    def test_wt04_points_come_only_from_its_actual_responses(self):
        self.window.deiconify()
        self.window.update()
        chart = self.window.api_charts
        self.receive([self.wt01])
        self.assertEqual(chart.history.points('wt_04_node', 'wind_speed_m_s'), [])
        first = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 31.2)
        second = self.record('wt_04_node', '2026-11-28T12:00:01+00:00', 42.3)
        self.receive([self.wt01, first])
        self.receive([self.wt01, second])
        self.assertEqual(chart.history.points('wt_04_node', 'wind_speed_m_s'),
                         [(measurement_time(first['timestamp']), 31.2),
                          (measurement_time(second['timestamp']), 42.3)])
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.receive([self.wt01])
        self.assertEqual(chart.history.points('wt_04_node', 'wind_speed_m_s'), [])
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))

    def test_missing_metric_is_hidden_and_does_not_reconnect_to_old_history(self):
        self.window.deiconify()
        self.window.update()
        chart = self.window.api_charts
        live = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 11)
        self.receive([self.wt01, live])
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        missing = deepcopy(live)
        missing['metrics'] = {'rotor_rpm': 15}
        self.receive([self.wt01, missing])
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))
        self.assertEqual(chart.history.points('wt_04_node', 'wind_speed_m_s'), [])
        new_live = self.record('wt_04_node', '2026-11-28T12:00:01+00:00', 12)
        self.receive([self.wt01, new_live])
        self.assertEqual(chart.history.points('wt_04_node', 'wind_speed_m_s'),
                         [(measurement_time(new_live['timestamp']), 12)])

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
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.animation.return_value += charts.FADE_SECONDS + 0.01
        charts.draw()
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

    def test_station_tiles_select_parameter_and_show_only_live_data(self):
        self.window.deiconify()
        chart = self.window.api_charts
        self.window.update()
        self.assertEqual(set(self.window.device_cards['substation_gw'].tiles), {'total_farm_power_mw', 'connected_turbines_online'})
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))
        self.assertIn('archiwalny', chart.legend['substation_gw'].cget('text'))
        live = deepcopy(self.station)
        live['timestamp'] = '2026-11-28T12:00:00+00:00'
        self.receive([self.wt01, live])
        self.window.device_cards['substation_gw'].tiles['connected_turbines_online']._clicked()
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.window.update()
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.assertEqual(chart.selected_parameter.get(), 'connected_turbines_online')
        self.assertEqual(chart.parameter_title.cget('text'), 'Turbiny online')
        self.assertEqual(json.loads(self.window.api_json.get('1.0', 'end'))['device_id'], 'substation_gw')
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.receive([self.wt01])
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))
        self.receive([self.wt01, live])
        self.assertEqual(chart.selected_parameter.get(), 'connected_turbines_online')
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.receive(error=URLError('timeout'))
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))

    def test_turbine_tiles_select_numeric_boolean_and_text_parameters(self):
        self.window.deiconify()
        wt01 = deepcopy(self.wt01)
        wt04 = self.record('wt_04_node', '2026-11-28T12:00:00+00:00', 9)
        wt01['metrics'].update(test_flag=False, test_status='CLOSED')
        wt04['metrics'].update(test_flag=True, test_status='OPEN')
        self.receive([wt01, wt04])
        self.window.update()
        charts = self.window.api_charts
        self.window.device_cards['wt_01_node'].tiles['wind_speed_m_s']._clicked()
        for key in ('wind_speed_m_s', 'test_flag', 'test_status'):
            self.window.device_cards['wt_01_node'].tiles[key]._clicked()
            self.window.device_cards['wt_04_node'].tiles[key]._clicked()
            self.animation.return_value += charts.FADE_SECONDS + 0.01
            charts.draw()
            self.assertEqual(charts.selected_parameter.get(), key)
            self.assertEqual(charts._displayed_parameter, key)
            self.assertTrue(charts.canvas.find_withtag('wt_01_node'))
            self.assertTrue(charts.canvas.find_withtag('wt_04_node'))
        self.receive([wt01])
        for key in ('wind_speed_m_s', 'test_flag', 'test_status'):
            self.window.device_cards['wt_01_node'].tiles[key]._clicked()
            self.animation.return_value += charts.FADE_SECONDS + 0.01
            charts.draw()
            self.assertFalse(charts.canvas.find_withtag('wt_04_node'))
            self.assertTrue(charts.canvas.find_withtag('wt_01_node'))

    def test_missing_data_is_hidden_immediately_and_return_fades_in(self):
        import ui_theme

        self.window.deiconify()
        self.window.update()
        wt04 = self.record('wt_04_node', self.wt01['timestamp'], 9)
        station = deepcopy(self.station)
        station['timestamp'] = self.wt01['timestamp']
        self.receive([self.wt01, wt04, station])
        chart = self.window.api_charts
        for device_id, metric, color in (('wt_04_node', 'wind_speed_m_s', '#8b5bb2'),
                                         ('substation_gw', 'total_farm_power_mw', '#346fa4')):
            self.window.device_cards[device_id].tiles[metric]._clicked()
            self.animation.return_value += 0.31
            chart.draw()
            self.receive([self.wt01])
            self.animation.return_value += 0.31
            chart.draw()
            self.receive([self.wt01, wt04, station])
            item = chart.canvas.find_withtag(device_id)[0]
            self.assertEqual(chart.canvas.itemcget(item, 'fill'), ui_theme.CHART_BG)
            self.animation.return_value += 0.15
            chart.draw()
            item = chart.canvas.find_withtag(device_id)[0]
            self.assertNotIn(chart.canvas.itemcget(item, 'fill'), (ui_theme.CHART_BG, color))
            self.animation.return_value += 0.16
            chart.draw()
            self.assertEqual(chart.canvas.itemcget(chart.canvas.find_withtag(device_id)[0], 'fill'), color)
            self.receive([self.wt01])
            self.assertFalse(chart.canvas.find_withtag(device_id))
            self.assertIn('nieaktualny', chart.legend[device_id].cget('text'))
            self.assertFalse(chart.canvas.find_withtag('fading_series'))
            self.assertNotIn(device_id, chart.history.samples)
            self.animation.return_value += 0.15
            chart.draw()
            self.assertFalse(chart.canvas.find_withtag('fading_series'))
            self.animation.return_value += 0.16
            chart.draw()
            self.assertFalse(chart.canvas.find_withtag('fading_series'))
            self.receive([self.wt01, wt04, station])
            self.assertEqual(chart.canvas.itemcget(chart.canvas.find_withtag(device_id)[0], 'fill'), ui_theme.CHART_BG)

    def test_parameter_switch_fades_old_then_shows_correct_new_title(self):
        import ui_theme

        self.window.deiconify()
        record = deepcopy(self.wt01)
        record['metrics']['rotor_rpm'] = 14
        self.receive([record])
        self.window.update()
        chart = self.window.api_charts
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.window.device_cards['wt_01_node'].tiles['rotor_rpm']._clicked()
        self.assertEqual(chart.parameter_title.cget('text'), 'Prędkość wiatru (m/s)')
        self.animation.return_value += 0.15
        chart.draw()
        fading_color = chart.canvas.itemcget(chart.canvas.find_withtag('wt_01_node')[0], 'fill')
        self.assertNotIn(fading_color, (ui_theme.CHART_BG, '#087e78'))
        self.animation.return_value += 0.16
        chart.draw()
        self.assertEqual(chart.parameter_title.cget('text'), 'Obroty wirnika (obr./min)')
        self.assertEqual(chart.canvas.itemcget(chart.canvas.find_withtag('wt_01_node')[0], 'fill'), ui_theme.CHART_BG)

    def test_archived_series_disappears_immediately_and_return_starts_new_series(self):
        import ui_theme

        self.window.deiconify()
        self.window.update()
        live = self.record('wt_04_node', self.wt01['timestamp'], 9)
        self.receive([self.wt01, live])
        chart = self.window.api_charts
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.receive([self.wt01])
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.animation.return_value += chart.FADE_SECONDS / 2
        chart.draw()
        self.receive([self.wt01, live])
        returned = chart.canvas.find_withtag('wt_04_node')[0]
        self.assertEqual(chart.canvas.itemcget(returned, 'fill'), ui_theme.CHART_BG)
        self.assertEqual(len(chart.history.points('wt_04_node', 'wind_speed_m_s')), 1)
        self.assertFalse(chart.canvas.find_withtag('fading_series'))

    def test_all_device_metrics_are_tiles_and_selectable(self):
        metrics = {'cabinet_door_open', 'grid_breaker_status',
                   'raw_vibration_suppressed_for_bandwidth'}
        wt01 = deepcopy(self.wt01)
        wt01['metrics'].update(cabinet_door_open=True, grid_breaker_status='CLOSED',
                               raw_vibration_suppressed_for_bandwidth=True)
        station = deepcopy(self.station)
        station['timestamp'] = wt01['timestamp']
        station['metrics']['cabinet_door_open'] = False
        self.receive([wt01, station])
        self.assertTrue(metrics.issubset(self.window.device_cards['wt_01_node'].tiles))
        self.assertIn('cabinet_door_open', self.window.device_cards['substation_gw'].tiles)
        self.window.device_cards['wt_01_node'].tiles['grid_breaker_status']._clicked()
        self.animation.return_value += 0.31
        self.window.api_charts.draw()
        self.assertEqual(self.window.api_charts._displayed_parameter, 'grid_breaker_status')
        self.assertEqual(json.loads(self.window.api_json.get('1.0', 'end'))['device_id'], 'wt_01_node')

    def test_tiles_select_device_chart_and_preserve_selection_during_refresh(self):
        self.window.deiconify()
        wt04 = self.record('wt_04_node', self.wt01['timestamp'], 9)
        station = deepcopy(self.station)
        station['timestamp'] = self.wt01['timestamp']
        self.receive([self.wt01, wt04, station])
        self.window.update()
        card = self.window.device_cards['wt_04_node']
        card.tiles['wind_speed_m_s'].name.event_generate('<Button-1>')
        self.assertEqual(self.window.selected_device, 'wt_04_node')
        self.assertEqual(self.window.api_charts._requested_group, ('wt_01_node', 'wt_04_node'))
        self.assertEqual(json.loads(self.window.api_json.get('1.0', 'end'))['device_id'], 'wt_04_node')
        self.receive([self.wt01, station])
        self.assertEqual(card.freshness.get(), 'DANE ARCHIWALNE')
        self.assertEqual(card.tiles['wind_speed_m_s'].value.cget('text'), '9 m/s')
        self.assertEqual(self.window.selected_device, 'wt_04_node')
        self.assertNotIn('wt_04_node', self.window.api_charts.current)
        self.window.device_cards['substation_gw'].tiles['total_farm_power_mw']._clicked()
        self.animation.return_value += 0.31
        self.window.api_charts.draw()
        self.assertEqual(self.window.api_charts._displayed_group, ('substation_gw',))
        self.assertEqual(self.window.api_charts._displayed_parameter, 'total_farm_power_mw')
        self.assertTrue(self.window.api_charts.canvas.find_withtag('substation_gw'))
        self.assertEqual(json.loads(self.window.api_json.get('1.0', 'end'))['device_id'], 'substation_gw')

    def test_unknown_device_is_retained_without_adding_a_tenth_card(self):
        self.window.deiconify()
        extra = {'device_id': 'new_sensor', 'device_name': 'Nowy czujnik',
                 'timestamp': self.wt01['timestamp'], 'is_anomaly': False,
                 'metrics': {'temperature': 18, **{f'wartosc_{i}': i for i in range(9)}}}
        self.receive([self.wt01, extra])
        self.window.update()
        self.assertIn('new_sensor', self.window.api_records)
        self.assertNotIn('new_sensor', self.window.device_cards)
        self.assertNotIn('new_sensor', self.window.json_panel.cards)
        self.assertEqual(len(self.window.device_cards), 9)

    def test_json_scroll_position_survives_refresh_of_selected_device(self):
        self.window.deiconify()
        self.window.notebook.select(self.window.json_panel)
        record = deepcopy(self.wt01)
        record['long_data'] = list(range(100))
        self.receive([record])
        self.window.update()
        self.window.api_json.yview_moveto(0.5)
        self.window.update()
        before = self.window.api_json.yview()[0]
        record['metrics']['wind_speed_m_s'] = 12
        self.receive([record])
        self.window.update()
        self.assertAlmostEqual(self.window.api_json.yview()[0], before, delta=0.03)
        self.assertEqual(json.loads(self.window.api_json.get('1.0', 'end'))['metrics']['wind_speed_m_s'], 12)

    def test_rolling_20_second_window_moves_and_discards_old_points_on_both_charts(self):
        self.window.deiconify()
        old = self.record('wt_01_node', '2026-11-28T11:59:42+00:00', 6)
        station = deepcopy(self.station)
        station['timestamp'] = old['timestamp']
        self.receive([old, station])
        station['timestamp'] = '2026-11-28T12:00:00+00:00'
        self.receive([self.wt01, station])
        self.window.update()
        chart = self.window.api_charts
        for key in ('wt_01_node', 'substation_gw'):
            self.assertEqual(len(chart.history.samples[key]), 2)
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.clock.return_value = self.now + timedelta(seconds=2)
        self.window.after(650, self.window.quit)
        self.window.mainloop()
        for key in ('wt_01_node', 'substation_gw'):
            self.assertEqual(len(chart.history.samples[key]), 1)
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        texts = [chart.canvas.itemcget(item, 'text') for item in chart.canvas.find_all()
                 if chart.canvas.type(item) == 'text']
        self.assertIn('12:00:03', texts)
        self.assertIn('11:59:43', texts)
        self.window.device_cards['substation_gw'].tiles['total_farm_power_mw']._clicked()
        self.animation.return_value += 0.31
        chart.draw()
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.clock.return_value = self.now + timedelta(seconds=21)
        chart.draw()
        for key in ('wt_01_node', 'substation_gw'):
            self.assertEqual(len(chart.history.samples[key]), 0)
            self.assertFalse(chart.canvas.find_withtag(key))

    def test_both_charts_redraw_smoothly_between_api_responses(self):
        self.window.deiconify()
        for seconds, value in ((58, 3), (59, 9), (0, 6)):
            timestamp = f'2026-11-28T11:59:{seconds:02d}+00:00' if seconds else '2026-11-28T12:00:00+00:00'
            turbine = self.record('wt_01_node', timestamp, value)
            wt04 = self.record('wt_04_node', timestamp, value + 1)
            station = deepcopy(self.station)
            station['timestamp'] = timestamp
            station['metrics']['total_farm_power_mw'] = value
            self.receive([turbine, wt04, station])
        self.window.update()
        chart = self.window.api_charts
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.window.device_cards['wt_04_node'].tiles['wind_speed_m_s']._clicked()
        for device_id, metric in (('wt_01_node', 'wind_speed_m_s'),
                                  ('substation_gw', 'total_farm_power_mw')):
            if (device_id, metric) not in self.window.selected_tiles:
                self.window.device_cards[device_id].tiles[metric]._clicked()
            self.animation.return_value += 0.31
            chart.draw()
            items = chart.canvas.find_withtag(device_id)
            self.assertTrue(items)
            self.assertGreater(len(chart.canvas.coords(items[0])), 6)
            x_before = chart.canvas.coords(items[0])[0]
            self.clock.return_value += timedelta(milliseconds=200)
            self.window.after(180, self.window.quit)
            self.window.mainloop()
            current = chart.canvas.find_withtag(device_id)
            self.assertTrue(current)
            self.assertLess(chart.canvas.coords(current[0])[0], x_before)


if __name__ == '__main__':
    unittest.main()
