"""Integracja widoku urządzeń bez połączeń sieciowych i zapisu dziennika."""
import unittest
from queue import Queue
from unittest.mock import patch

from app import EcoWindApp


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
        self.archived = [
            sample('ndt_xray_01', True, '2026-11-28T14:35:19Z'),
            sample('ndt_ut_02', True, '2026-11-28T14:35:19Z'),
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
        table = self.app.api_table
        column = list(table['columns']).index('freshness')
        return {item: table.item(item, 'values')[column] for item in table.get_children()}

    def test_live_and_archived_records_survive_refresh_and_failure(self):
        wt = sample('wt_01_node', True, '2026-11-28T16:22:01Z')
        self.receive([wt])
        self.assertEqual(self.freshness(), {
            'wt_01_node': 'Aktualny',
            'ndt_xray_01': 'Archiwalny',
            'ndt_ut_02': 'Archiwalny',
        })
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek')])

        # Wcześniejsza próbka X-Ray nie powoduje zapisu; dopiero aktualny
        # odczyt z serwera może zapoczątkować nowe zdarzenie w dzienniku.
        xray = sample('ndt_xray_01', True, '2026-11-28T16:22:02Z')
        self.receive([xray])
        self.assertEqual(self.freshness(), {
            'wt_01_node': 'Archiwalny',
            'ndt_xray_01': 'Aktualny',
            'ndt_ut_02': 'Archiwalny',
        })
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek'), ('ndt_xray_01', 'poczatek')])

        self.receive(error='timeout')
        self.assertEqual(set(self.freshness()), {'wt_01_node', 'ndt_xray_01', 'ndt_ut_02'})
        self.assertTrue(all(value == 'Archiwalny' for value in self.freshness().values()))
        self.assertEqual(self.logger.call_count, 2)

        wt['is_anomaly'] = False
        wt['timestamp'] = '2026-11-28T16:22:03Z'
        self.receive([wt])
        self.assertEqual(self.freshness()['wt_01_node'], 'Aktualny')
        self.assertEqual(self.freshness()['ndt_ut_02'], 'Archiwalny')
        self.assertEqual([(c.args[2], c.args[3]) for c in self.logger.call_args_list],
                         [('wt_01_node', 'poczatek'), ('ndt_xray_01', 'poczatek'),
                          ('wt_01_node', 'koniec')])

    def test_report_write_error_is_visible(self):
        self.worker.errors.put('brak miejsca na dysku')
        self.app.check_telemetry_errors()
        self.assertIn('niepełny', self.app.telemetry_status.get())
        self.assertIn('brak miejsca', self.app.telemetry_status.get())
        # Nie wyświetlaj okna dialogowego podczas sprzątania testu.
        self.app.telemetry_error = None


if __name__ == '__main__':
    unittest.main()
