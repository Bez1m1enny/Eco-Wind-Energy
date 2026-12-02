"""Testy odświeżania API bez sieci i bez uruchamiania pętli Tk."""
from queue import Queue
import unittest
from unittest.mock import Mock, patch

from app import EcoWindApp


class FakeWindow:
    api_request = EcoWindApp.api_request
    schedule_api = EcoWindApp.schedule_api
    api_tick = EcoWindApp.api_tick
    poll_api = EcoWindApp.poll_api

    def __init__(self):
        self.api_busy = False
        self.api_scheduled_pending = False
        self.api_manual_pending = False
        self.api_next = 101.0
        self.api_results = Queue()
        self.api_records = {}
        self.api_current_ids = set()
        self.api_last_time = None
        self.api_status = Mock()
        self.record_api_anomalies = Mock()
        self.update_api_anomaly_summary = Mock()
        self.api_charts = Mock()
        self.substation_chart = Mock()
        self.telemetry_worker = Mock()
        self.check_telemetry_errors = Mock()
        self.api_refresh_cards = Mock()
        self.timers = []

    def after(self, delay, callback):
        self.timers.append((delay, callback))
        return len(self.timers)


class ApiScheduleTests(unittest.TestCase):
    def setUp(self):
        self.window = FakeWindow()
        self.workers = []
        self.fetch = patch('app.fetch_telemetry').start()
        self.clock = patch('app.time.monotonic', return_value=100.0).start()
        self.thread = patch('app.threading.Thread', side_effect=self.make_thread).start()
        self.addCleanup(patch.stopall)
        self.payload = {'data': [{'device_id': 'wt_01', 'metrics': {'wind_speed_m_s': 2}}],
                        'generated_at': '2026-11-28T12:00:00Z'}
        self.fetch.return_value = self.payload

    def make_thread(self, target, daemon):
        self.assertTrue(daemon)
        thread = Mock()
        thread.start.side_effect = lambda: self.workers.append(target)
        return thread

    def complete(self):
        self.workers.pop(0)()
        self.window.poll_api()

    def test_one_second_schedule_unaffected_by_manual_request(self):
        self.window.schedule_api()
        self.assertEqual(self.window.timers[-1][0], 1000)
        self.window.api_request()
        self.complete()
        self.assertEqual(self.window.api_next, 101.0)
        self.clock.return_value = 101.0
        self.window.api_tick()
        self.assertEqual(self.window.api_next, 102.0)
        self.assertEqual(self.window.timers[-1][0], 1000)
        self.assertEqual(len(self.workers), 1)

    def test_long_request_does_not_overlap_and_starts_pending_requests(self):
        self.window.api_request()
        self.clock.return_value = 101.0
        self.window.api_tick()
        self.clock.return_value = 102.0
        self.window.api_tick()
        self.window.api_request()  # Kliknięcie podczas oczekiwania.
        self.assertEqual(len(self.workers), 1)
        self.assertTrue(self.window.api_scheduled_pending)
        self.assertTrue(self.window.api_manual_pending)
        self.complete()
        self.assertEqual(len(self.workers), 1)  # dodatkowe ręczne pobranie
        self.assertTrue(self.window.api_scheduled_pending)
        self.complete()
        self.assertEqual(len(self.workers), 1)  # zaległy termin automatyczny
        self.complete()
        self.assertEqual(len(self.workers), 0)
        self.assertFalse(self.window.api_busy)
        self.assertEqual(self.fetch.call_count, 3)
        self.assertEqual(self.window.api_next, 103.0)

    def test_failure_preserves_values_and_marks_them_archived(self):
        self.window.api_request()
        self.complete()
        self.assertEqual(self.window.api_current_ids, {'wt_01'})
        self.fetch.side_effect = TimeoutError('timeout')
        self.window.api_request()
        self.complete()
        self.assertEqual(self.window.api_records['wt_01'], self.payload['data'][0])
        self.assertEqual(self.window.api_current_ids, set())
        self.assertIn('archiwalne', self.window.api_status.set.call_args.args[0])

    def test_missed_ticks_are_skipped_without_a_burst(self):
        self.clock.return_value = 105.25
        self.window.api_tick()
        self.assertEqual(self.window.api_next, 106.0)
        self.assertEqual(self.window.timers[-1][0], 750)
        self.assertEqual(len(self.workers), 1)


if __name__ == '__main__':
    unittest.main()
