"""Integracja widoku urządzeń bez połączeń sieciowych i zapisu dziennika."""
import unittest
from queue import Queue
from unittest.mock import patch

from app import DEFAULT_URL, EcoWindApp


def sample(device_id, anomaly, timestamp):
    return {
        'device_id': device_id,
        'device_name': device_id,
        'timestamp': timestamp,
        'operation_mode': 'normal',
        'is_anomaly': anomaly,
        'metrics': {'value': 1},
    }


class ApiDeviceViewTests(unittest.TestCase):
    def setUp(self):
        source_patch = patch('app.selected_url', return_value=DEFAULT_URL)
        source_patch.start()
        self.addCleanup(source_patch.stop)
        self.archived = [
            sample('wt_04_node', True, '2026-11-28T14:35:19Z'),
            sample('wt_09_node', True, '2026-11-28T14:35:19Z'),
        ]
        archive_patch = patch('app.load_archived_telemetry', return_value=self.archived)
        request_patch = patch.object(EcoWindApp, 'api_request')
        logger_patch = patch('app.zapisz_zdarzenie')
        worker_patch = patch('app.IncidentTelemetryWorker')
        archive_patch.start()
        request_patch.start()
        self.logger = logger_patch.start()
        worker = worker_patch.start().return_value
        self.worker = worker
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
        payload = None if error else {
            'data': records,
            'generated_at': '2026-11-28T16:22:00Z',
        }
        self.app.api_results.put((payload, error))
        self.app.after_cancel(self.app.api_poll_timer)
        self.app.poll_api()
        self.app.update_idletasks()

    def freshness(self):
        return {device: card.freshness.get().capitalize()
                for device, card in self.app.device_cards.items() if device in self.app.api_records}

    def test_live_and_archived_records_survive_refresh_and_failure(self):
        wt = sample('wt_01_node', True, '2026-11-28T16:22:01Z')
        self.receive([wt])
        self.assertEqual(self.freshness(), {
            'wt_01_node': 'Aktualne dane',
            'wt_04_node': 'Dane archiwalne',
            'wt_09_node': 'Dane archiwalne',
        })
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek')])

        # Wcześniejsza próbka WT-04 nie powoduje zapisu; dopiero aktualny
        # odczyt z serwera może zapoczątkować nowe zdarzenie w dzienniku.
        xray = sample('wt_04_node', True, '2026-11-28T16:22:02Z')
        self.receive([xray])
        self.assertEqual(self.freshness(), {
            'wt_01_node': 'Dane archiwalne',
            'wt_04_node': 'Aktualne dane',
            'wt_09_node': 'Dane archiwalne',
        })
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek'), ('wt_04_node', 'poczatek')])

        self.receive(error='timeout')
        self.assertEqual(set(self.freshness()), {'wt_01_node', 'wt_04_node', 'wt_09_node'})
        self.assertTrue(all(value == 'Dane archiwalne' for value in self.freshness().values()))
        self.assertEqual(self.logger.call_count, 2)

        wt['is_anomaly'] = False
        wt['timestamp'] = '2026-11-28T16:22:03Z'
        self.receive([wt])
        self.assertEqual(self.freshness()['wt_01_node'], 'Aktualne dane')
        self.assertEqual(self.freshness()['wt_09_node'], 'Dane archiwalne')
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek'), ('wt_04_node', 'poczatek'),
                          ('wt_01_node', 'koniec')])

    def test_device_status_follows_current_records_anomalies_and_connection(self):
        wt = sample('wt_01_node', True, '2026-11-28T16:22:01Z')
        xray = sample('wt_04_node', False, '2026-11-28T16:22:01Z')
        unclassified = sample('wt_09_node', None, '2026-11-28T16:22:01Z')
        self.receive([wt, xray, unclassified])
        def status(device):
            return self.app.device_cards[device].device_status.get()
        self.assertEqual(status('wt_01_node'), 'ANOMALIA')
        self.assertEqual(status('wt_04_node'), 'BEZ ANOMALII')
        self.assertEqual(status('wt_09_node'), 'BRAK OCENY')
        self.app.select_metric('wt_01_node', 'value')
        self.app.select_device('wt_04_node')
        self.assertEqual(self.app.selected_device, 'wt_04_node')
        self.assertEqual(self.app.selected_tiles, {('wt_01_node', 'value')})
        self.receive([xray])
        self.assertEqual(status('wt_01_node'), 'NIEZNANY')
        self.assertEqual(status('wt_09_node'), 'NIEZNANY')
        self.assertEqual(self.app.device_cards['wt_01_node'].freshness_label.winfo_manager(), 'pack')
        self.assertFalse(self.app.device_cards['wt_04_node'].freshness_label.winfo_manager())
        self.receive(error='timeout')
        self.assertTrue(all(card.device_status.get() == 'NIEZNANY' for card in self.app.device_cards.values()))

    def test_report_write_error_is_visible(self):
        self.worker.errors.put('brak miejsca na dysku')
        self.app.check_telemetry_errors()
        self.assertIn('niepełny', self.app.telemetry_status.get())
        self.assertIn('brak miejsca', self.app.telemetry_status.get())
        # Nie wyświetlaj okna dialogowego podczas sprzątania testu.
        self.app.telemetry_error = None


if __name__ == '__main__':
    unittest.main()
