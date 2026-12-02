"""Regresja niezależnego wykrywania anomalii urządzeń API."""
import unittest
from queue import Queue
from unittest.mock import patch

from app import EcoWindApp


def sample(device_id, anomaly, timestamp='2026-11-28T12:00:00Z'):
    result = {
        'device_id': device_id,
        'device_name': device_id,
        'timestamp': timestamp,
        'operation_mode': 'normal',
        'metrics': {'value': 1},
    }
    if anomaly is not None:
        result['is_anomaly'] = anomaly
    return result


class IndependentAnomalyTests(unittest.TestCase):
    def setUp(self):
        archive_patch = patch('app.load_archived_telemetry', return_value=[])
        request_patch = patch.object(EcoWindApp, 'api_request')
        logger_patch = patch('app.zapisz_zdarzenie')
        worker_patch = patch('app.IncidentTelemetryWorker')
        archive_patch.start()
        request_patch.start()
        self.logger = logger_patch.start()
        worker = worker_patch.start().return_value
        worker.errors = Queue()
        worker.is_alive.return_value = False
        self.addCleanup(archive_patch.stop)
        self.addCleanup(request_patch.stop)
        self.addCleanup(logger_patch.stop)
        self.addCleanup(worker_patch.stop)
        self.app = EcoWindApp()
        self.app.withdraw()
        self.addCleanup(self.app.close)

    def receive(self, records=None, error=None):
        payload = None if error else {'data': records, 'generated_at': '2026-11-28T12:00:00Z'}
        self.app.api_results.put((payload, error))
        self.app.after_cancel(self.app.api_poll_timer)
        self.app.poll_api()
        self.app.update_idletasks()

    def logged(self):
        return [(call.args[2], call.args[3]) for call in self.logger.call_args_list]

    def row_anomalies(self):
        return {device: ('Tak' if card.device_status.get() == 'ANOMALIA'
                         else 'Nie' if card.device_status.get() == 'BEZ ANOMALII' else '—')
                for device, card in self.app.device_cards.items()}

    def test_one_of_three_detected_and_shown_without_other_devices_in_alarm(self):
        self.receive([sample('wt_01', False), sample('wt_04', True), sample('stacja', False)])
        self.assertEqual(self.logged(), [('wt_04', 'poczatek')])
        self.assertEqual(self.row_anomalies(), {'wt_01': 'Nie', 'wt_04': 'Tak', 'stacja': 'Nie'})
        # Identyczny odczyt nie powinien powtarzać wpisu o początku incydentu.
        self.receive([sample('wt_01', False), sample('wt_04', True), sample('stacja', False)])
        self.assertEqual(self.logged(), [('wt_04', 'poczatek')])

    def test_independent_transitions_and_missing_do_not_close_incident(self):
        self.receive([sample('wt_01', True), sample('wt_04', False), sample('stacja', False)])
        self.receive([sample('wt_01', True), sample('wt_04', True), sample('stacja', False)])
        self.assertEqual(self.logged(), [('wt_01', 'poczatek'), ('wt_04', 'poczatek')])
        # Brak urządzenia i brak flagi nie oznaczają jego wyzdrowienia.
        self.receive([sample('wt_01', None), sample('stacja', False)])
        self.receive(error='timeout')
        self.assertEqual(self.logged(), [('wt_01', 'poczatek'), ('wt_04', 'poczatek')])
        self.assertTrue(self.app.api_anomaly_state['wt_01'])
        self.assertTrue(self.app.api_anomaly_state['wt_04'])
        self.receive([sample('wt_01', False), sample('wt_04', True), sample('stacja', False)])
        self.assertEqual(self.logged(), [('wt_01', 'poczatek'), ('wt_04', 'poczatek'),
                                        ('wt_01', 'koniec')])
        self.receive([sample('wt_04', False)])
        self.assertEqual(self.logged()[-1], ('wt_04', 'koniec'))
        self.assertEqual(len(self.logged()), 4)

    def test_summary_highlights_single_current_anomaly_and_marks_failure_stale(self):
        records = [sample('wt_01', False), sample('wt_04', True), sample('stacja', False)]
        records[1]['device_name'] = 'WT-04'
        self.receive(records)
        summary = self.app.api_anomaly_summary.get()
        self.assertIn('WT-04', summary)
        self.assertIn('1', summary)

        # Ostatni alarm musi być zachowany jako nieaktualny po błędzie sieci.
        self.receive(error='timeout')
        summary = self.app.api_anomaly_summary.get().lower()
        self.assertIn('nieaktual', summary)
        self.assertIn('wt-04', summary)

        # Dopiero nowy, jednoznaczny odczyt może wskazywać brak anomalii.
        self.receive([sample('wt_01', False), sample('wt_04', False), sample('stacja', False)])
        self.assertIn('brak', self.app.api_anomaly_summary.get().lower())

    def test_summary_keeps_last_alarm_as_stale_when_device_missing(self):
        device = sample('wt_04', True)
        device['device_name'] = 'WT-04'
        self.receive([sample('wt_01', False), device])
        self.receive([sample('wt_01', False)])
        summary = self.app.api_anomaly_summary.get().lower()
        self.assertIn('wt-04', summary)
        self.assertIn('nieaktual', summary)
        self.assertEqual(self.logged(), [('wt_04', 'poczatek')])

    def test_missing_flag_does_not_hide_previous_alarm(self):
        self.receive([sample('wt_01', False), sample('wt_04', True)])
        self.receive([sample('wt_01', False), sample('wt_04', None)])
        summary = self.app.api_anomaly_summary.get().lower()
        self.assertIn('wt_04', summary)
        self.assertIn('nieaktual', summary)
        self.receive(error='timeout')
        self.assertIn('wt_04', self.app.api_anomaly_summary.get().lower())
        self.assertEqual(self.logged(), [('wt_04', 'poczatek')])

    def test_comparison_chart_shows_independent_anomaly_states(self):
        self.receive([sample('wt_01_node', False), sample('wt_04_node', True), sample('substation_gw', False)])
        labels = self.app.api_charts.legend
        self.assertIn('ANOMALIA', labels['wt_04_node'].cget('text'))
        self.assertIn('brak anomalii', labels['wt_01_node'].cget('text'))
        self.receive(error='timeout')
        self.assertIn('ostatnio ANOMALIA', labels['wt_04_node'].cget('text'))
        self.assertIn('nieaktualny', labels['wt_04_node'].cget('text').lower())
        self.receive([sample('wt_01_node', False), sample('wt_04_node', False)])
        self.assertIn('brak anomalii', labels['wt_04_node'].cget('text'))


if __name__ == '__main__':
    unittest.main()
