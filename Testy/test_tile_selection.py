"""Wybór, łączenie i wyłączanie serii przez kafelki urządzeń."""
from copy import deepcopy
from datetime import datetime, timezone
from queue import Queue
import tkinter as tk
import unittest
from unittest.mock import patch

from app import DEFAULT_URL, EcoWindApp
from telemetry_tiles import DeviceCard


class TileSelectionTests(unittest.TestCase):
    def setUp(self):
        patch('app.selected_url', return_value=DEFAULT_URL).start()
        self.now = datetime(2026, 11, 28, 12, 0, 1, tzinfo=timezone.utc)
        self.animation = patch('api_charts.animation_time', return_value=100.0).start()
        patch('api_charts.utc_now', return_value=self.now).start()
        self.records = [self.record('wt_01_node', 8, 14), self.record('wt_04_node', 9, 15),
                        {'device_id': 'substation_gw', 'device_name': 'Stacja',
                         'timestamp': self.now.isoformat(), 'is_anomaly': False,
                         'metrics': {'total_farm_power_mw': 100}}]
        patch('app.load_archived_telemetry', return_value=deepcopy(self.records)).start()
        patch('app.zapisz_zdarzenie').start()
        worker = patch('app.IncidentTelemetryWorker').start().return_value
        worker.errors = Queue()
        worker.is_alive.return_value = False
        self.addCleanup(patch.stopall)
        def chart_card(*args, **kwargs):
            kwargs['metric_selectable'] = True
            return DeviceCard(*args, **kwargs)
        patch('app.DeviceCard', side_effect=chart_card).start()
        try:
            with patch.object(EcoWindApp, 'api_request'):
                self.app = EcoWindApp()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.addCleanup(self.app.close)
        # Wykres jest widoczny wyłącznie w tym teście; usuń go przed
        # zamknięciem okna, tak jak w zwykłym widoku bez wykresu.
        self.addCleanup(self.app.api_charts.destroy)
        self.app.after_cancel(self.app.api_timer)
        self.app.api_timer = None
        self.app.api_charts.pack(side='bottom', fill='both', expand=True, before=self.app.tiles_container)
        self.app.update()

    def record(self, device_id, wind, rotor):
        return {'device_id': device_id, 'device_name': device_id,
                'timestamp': self.now.isoformat(), 'is_anomaly': False,
                'metrics': {'wind_speed_m_s': wind, 'rotor_rpm': rotor}}

    def receive(self, records):
        self.app.api_results.put(({'data': deepcopy(records), 'generated_at': self.now.isoformat()}, None))
        self.app.after_cancel(self.app.api_poll_timer)
        self.app.poll_api()
        self.app.update()

    def click(self, device, metric):
        self.app.device_cards[device].tiles[metric]._clicked()
        self.animation.return_value += self.app.api_charts.FADE_SECONDS + 0.01
        self.app.api_charts.draw()

    def test_default_single_both_and_toggle_back_to_empty(self):
        self.receive(self.records)
        chart = self.app.api_charts
        self.assertEqual(self.app.selected_tiles, set())
        self.assertEqual(chart.cget('text').strip(), 'Wykres')
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        texts = [chart.canvas.itemcget(i, 'text') for i in chart.canvas.find_all()
                 if chart.canvas.type(i) == 'text']
        self.assertIn('Wybierz kafelek, aby wyświetlić wykres', texts)

        self.click('wt_01_node', 'wind_speed_m_s')
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-01')
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.click('wt_04_node', 'wind_speed_m_s')
        self.assertEqual(chart.cget('text').strip(), 'Turbiny WT-01 i WT-04')
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.click('wt_01_node', 'wind_speed_m_s')
        self.assertEqual(self.app.selected_tiles, {('wt_04_node', 'wind_speed_m_s')})
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-04')
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.click('wt_01_node', 'wind_speed_m_s')
        self.assertEqual(chart.cget('text').strip(), 'Turbiny WT-01 i WT-04')
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.click('wt_04_node', 'wind_speed_m_s')
        self.assertEqual(self.app.selected_tiles, {('wt_01_node', 'wind_speed_m_s')})
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-01')
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.click('wt_01_node', 'wind_speed_m_s')
        self.assertEqual(self.app.selected_tiles, set())
        self.assertEqual(chart.cget('text').strip(), 'Wykres')
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.receive(self.records)
        self.assertEqual(self.app.selected_tiles, set())
        self.assertEqual(chart.cget('text').strip(), 'Wykres')

    def test_archived_turbine_is_never_drawn_or_counted_as_second_line(self):
        self.receive([self.records[0]])
        chart = self.app.api_charts
        self.click('wt_04_node', 'wind_speed_m_s')
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-04')
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))
        self.click('wt_01_node', 'wind_speed_m_s')
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-01')
        self.assertTrue(chart.canvas.find_withtag('wt_01_node'))
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.receive(self.records)
        self.assertEqual(chart.cget('text').strip(), 'Turbiny WT-01 i WT-04')
        self.assertTrue(chart.canvas.find_withtag('wt_04_node'))
        self.receive([self.records[0]])
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-01')
        self.assertFalse(chart.canvas.find_withtag('wt_04_node'))
        self.assertFalse(chart.canvas.find_withtag('fading_series'))

    def test_deselecting_one_turbine_keeps_other_line_visible_during_transition(self):
        self.receive(self.records)
        chart = self.app.api_charts
        self.click('wt_01_node', 'wind_speed_m_s')
        self.click('wt_04_node', 'wind_speed_m_s')
        self.animation.return_value += chart.FADE_SECONDS + 0.01
        chart.draw()
        for removed, retained in (('wt_01_node', 'wt_04_node'), ('wt_04_node', 'wt_01_node')):
            if (retained, 'wind_speed_m_s') not in self.app.selected_tiles:
                self.click(retained, 'wind_speed_m_s')
                self.animation.return_value += chart.FADE_SECONDS + 0.01
                chart.draw()
            if (removed, 'wind_speed_m_s') not in self.app.selected_tiles:
                self.click(removed, 'wind_speed_m_s')
                self.animation.return_value += chart.FADE_SECONDS + 0.01
                chart.draw()
            before = chart.canvas.itemcget(chart.canvas.find_withtag(retained)[0], 'fill')
            self.app.device_cards[removed].tiles['wind_speed_m_s']._clicked()
            line = chart.canvas.find_withtag(retained)
            self.assertTrue(line)
            self.assertEqual(chart.canvas.itemcget(line[0], 'fill'), before)
            self.assertEqual(self.app.selected_tiles, {(retained, 'wind_speed_m_s')})
            self.animation.return_value += chart.FADE_SECONDS / 2
            chart.draw()
            self.assertTrue(chart.canvas.find_withtag(retained))
            self.assertEqual(chart.canvas.itemcget(chart.canvas.find_withtag(retained)[0], 'fill'), before)
    def test_different_parameter_replaces_old_selection_and_station_is_independent(self):
        self.receive(self.records)
        chart = self.app.api_charts
        self.click('wt_01_node', 'wind_speed_m_s')
        self.click('wt_04_node', 'rotor_rpm')
        self.assertEqual(self.app.selected_tiles, {('wt_04_node', 'rotor_rpm')})
        self.assertEqual(chart.cget('text').strip(), 'Turbina WT-04')
        self.assertFalse(chart.canvas.find_withtag('wt_01_node'))
        self.click('substation_gw', 'total_farm_power_mw')
        self.assertEqual(self.app.selected_tiles, {('substation_gw', 'total_farm_power_mw')})
        self.assertEqual(chart.cget('text').strip(), 'Stacja transformatorowa')
        self.assertTrue(chart.canvas.find_withtag('substation_gw'))
        self.click('substation_gw', 'total_farm_power_mw')
        self.assertEqual(chart.cget('text').strip(), 'Wykres')
        self.assertFalse(chart.canvas.find_withtag('substation_gw'))


if __name__ == '__main__':
    unittest.main()
