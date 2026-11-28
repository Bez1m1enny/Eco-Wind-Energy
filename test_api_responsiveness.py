"""Tk integration: a slow API call must not block the UI or overlap requests."""
import threading
import time
import unittest
from queue import Queue
from unittest.mock import patch

from app import EcoWindApp


class ApiResponsivenessTests(unittest.TestCase):
    def test_slow_fetch_manual_refresh_timeout_and_charts(self):
        release = threading.Event()
        lock = threading.Lock()
        state = {'active': 0, 'maximum': 0, 'calls': 0, 'heartbeats': 0}
        record = {'device_id': 'wt_01', 'device_name': 'WT-01',
                  'timestamp': '2026-11-28T12:00:00+00:00',
                  'is_anomaly': False, 'metrics': {'wind_speed_m_s': 10, 'rotor_rpm': 14}}

        def fetch():
            with lock:
                state['active'] += 1
                state['maximum'] = max(state['active'], state['maximum'])
                state['calls'] += 1
                call = state['calls']
            try:
                if call == 1:
                    if not release.wait(4):
                        raise TimeoutError('Test nie zwolnił żądania')
                    return {'generated_at': '2026-11-28T12:00:00Z', 'data': [record]}
                raise TimeoutError('Testowy brak połączenia')
            finally:
                with lock:
                    state['active'] -= 1

        with patch('app.fetch_telemetry', side_effect=fetch), patch('app.load_archived_telemetry', return_value=[]), patch('app.zapisz_zdarzenie'), patch('app.IncidentTelemetryWorker') as worker_class:
            worker_class.return_value.errors = Queue()
            worker_class.return_value.is_alive.return_value = False
            window = EcoWindApp()
            window.withdraw()
            try:
                initial_deadline = window.api_next
                def heartbeat():
                    state['heartbeats'] += 1
                    if state['heartbeats'] < 12:
                        window.after(100, heartbeat)
                window.after(50, heartbeat)
                window.after(150, window.api_request)
                window.after(1250, release.set)
                deadline = time.monotonic() + 1.65
                while time.monotonic() < deadline:
                    window.update()
                    time.sleep(0.005)
                self.assertGreaterEqual(state['heartbeats'], 10)
                self.assertGreaterEqual(state['calls'], 2)
                self.assertEqual(state['maximum'], 1)
                self.assertGreaterEqual(window.api_next, initial_deadline + 1)
                self.assertIn('wt_01', window.api_records)
                self.assertEqual(window.api_current_ids, set())
                self.assertEqual(len(window.api_charts.history.samples['wt_01']), 1)
                self.assertIn('nieaktualne', window.api_charts.status.get())
                self.assertEqual(window.api_charts._selected_device(), 'wt_01')
                self.assertIn('wind_speed_m_s', window.api_charts.parameter_keys)
            finally:
                release.set()
                window.close()


if __name__ == '__main__':
    unittest.main()
