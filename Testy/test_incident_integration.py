"""Testy integracji rejestru bez uruchamiania GUI i połączeń z siecią."""
import json
import tempfile
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from app import EcoWindApp
from engine import Farm
from Raporty.Konfiguracja.logger import zapisz_zdarzenie


class IncidentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / 'incydenty.jsonl'
        self.obj = SimpleNamespace(events=[], events_dropped=0, latest={
            '01': {'timestamp': '2025-01-01T00:00:10Z'},
            '02': {'timestamp': '2025-01-01T00:00:10Z'}},
            incident_log_error=False, api_anomaly_state={})
        for name in ('record_incident', 'record_event', 'record_api_anomalies'):
            setattr(self.obj, name, MethodType(getattr(EcoWindApp, name), self.obj))
        self.patch = patch('app.zapisz_zdarzenie', side_effect=lambda *args, **kwargs:
                           zapisz_zdarzenie(*args, **kwargs, sciezka=self.file))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def records(self):
        if not self.file.exists():
            return []
        return [json.loads(line) for line in self.file.read_text(encoding='utf-8').splitlines()]

    def test_simulation_changes_logged_with_actual_and_model_times(self):
        self.obj.record_event({'tick': 1, 'turbine': '01', 'event': 'anomaly', 'value': True})
        self.obj.record_event({'tick': 1, 'turbine': '01', 'event': 'connection', 'value': False})
        self.obj.record_event({'tick': 1, 'turbine': '01', 'event': 'anomaly', 'value': False})
        self.obj.record_event({'tick': 1, 'turbine': '01', 'event': 'connection', 'value': True})
        self.obj.record_event({'tick': 1, 'turbine': '01', 'event': 'manual_values', 'value': {}})
        records = self.records()
        self.assertEqual([(r['rodzaj'], r['stan']) for r in records], [
            ('anomalia', 'poczatek'), ('utrata_lacznosci', 'poczatek'),
            ('anomalia', 'koniec'), ('utrata_lacznosci', 'koniec')])
        for item in records:
            self.assertEqual(item['zrodlo'], 'symulacja')
            self.assertEqual(item['urzadzenie'], '01')
            self.assertEqual(item['krok'], 1)
            self.assertEqual(item['czas_symulacji'], '2025-01-01T00:00:10Z')
            self.assertIn('czas_utc', item)

    def test_api_only_transitions_and_unknown_or_missing_does_not_end(self):
        def send(value, stamp='2026-11-28T00:00:00+00:00'):
            self.obj.record_api_anomalies([{'device_id': 'wt_01_node', 'timestamp': stamp,
                                            'is_anomaly': value}])
        send(False)
        send(True)
        send(True)
        send(None)
        self.obj.record_api_anomalies([])
        send(False, '2026-11-28T00:00:10+00:00')
        send(False)
        records = self.records()
        self.assertEqual([r['stan'] for r in records], ['poczatek', 'koniec'])
        self.assertEqual([r['zrodlo'] for r in records], ['api', 'api'])
        self.assertEqual([r['czas_zrodla'] for r in records],
                         ['2026-11-28T00:00:00+00:00', '2026-11-28T00:00:10+00:00'])
        send(True, '')
        self.assertNotIn('czas_zrodla', self.records()[-1])

    def test_failed_write_warns_once_and_api_transition_is_retried(self):
        self.patch.stop()
        mock_logger = Mock(side_effect=[OSError('disk full'), OSError('disk full'), None])
        item = {'device_id': 'wt_01_node', 'is_anomaly': True}
        with patch('app.zapisz_zdarzenie', mock_logger), patch('app.messagebox.showwarning') as warning:
            self.obj.record_api_anomalies([item])
            self.obj.record_api_anomalies([item])
            self.assertNotIn('wt_01_node', self.obj.api_anomaly_state)
            self.assertEqual(warning.call_count, 1)
            self.obj.record_api_anomalies([item])
        self.assertEqual(mock_logger.call_count, 3)
        self.assertTrue(self.obj.api_anomaly_state['wt_01_node'])
        self.assertFalse(self.obj.incident_log_error)

    def test_reset_logs_termination_without_erasing_durable_file(self):
        farm = Farm(count=2, seed=1)
        farm.step()
        farm.set_anomaly('01', True)
        farm.set_connection('02', False)
        self.obj.farm = farm
        self.obj.stop = Mock()
        self.obj.wind_target = Mock()
        self.obj.wind_status = Mock()
        self.obj.step = Mock()
        self.obj.load_manual_values = Mock()
        self.obj.status = Mock()
        EcoWindApp.reset(self.obj)
        self.assertEqual([(x['rodzaj'], x['urzadzenie'], x['stan']) for x in self.records()],
                         [('anomalia', '01', 'koniec'), ('utrata_lacznosci', '02', 'koniec')])
        self.assertEqual(self.obj.events, [])
        self.assertTrue(self.file.is_file())
        self.assertFalse(farm.turbines[0]['anomaly'])
        self.assertTrue(farm.turbines[1]['connected'])


if __name__ == '__main__':
    unittest.main()
