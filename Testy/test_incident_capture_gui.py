"""Integracja okna i zapisu raportu w katalogu tymczasowym."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from app import EcoWindApp
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from historia_pomiarow import MeasurementHistoryManager


class IncidentCaptureGuiTests(unittest.TestCase):
    def test_incident_uses_actual_responses_and_finishes_on_close(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = IncidentTelemetryManager(directory, window_seconds=300)
            with patch('app.IncidentTelemetryManager', return_value=manager), \
                 patch('app.MeasurementHistoryManager', side_effect=lambda: MeasurementHistoryManager(Path(directory) / 'historia')), \
                 patch('app.load_archived_telemetry', return_value=[]), \
                 patch.object(EcoWindApp, 'api_request'), \
                 patch('app.zapisz_zdarzenie'):
                window = EcoWindApp()
                window.withdraw()
                def receive(value, error=None):
                    record = {'device_id': 'wt_04', 'timestamp': '2026-11-28T12:00:00Z',
                              'is_anomaly': value, 'metrics': {'test': 42, 'stan': 'OK'}}
                    payload = {'data': [record], 'generated_at': '2026-11-28T12:00:00Z'}
                    window.api_results.put((payload if error is None else None, error))
                    window.after_cancel(window.api_poll_timer)
                    window.poll_api()
                try:
                    receive(False)
                    receive(True)
                    receive(False)
                    receive(None, error='timeout testowy')
                    window.close()
                    deadline = time.monotonic() + 5
                    while window.telemetry_worker.is_alive() and time.monotonic() < deadline:
                        window.update()
                        time.sleep(0.01)
                    self.assertFalse(window.telemetry_worker.is_alive())
                    # Pozwól ostatniemu callbackowi zamknięcia usunąć okno Tk.
                    window.update()
                    files = list(Path(directory).glob('*.jsonl'))
                    self.assertEqual(len(files), 1)
                    rows = [json.loads(line) for line in files[0].read_text(encoding='utf-8').splitlines()]
                    kinds = [row['typ'] for row in rows]
                    self.assertIn('POCZATEK_ANOMALII', kinds)
                    self.assertIn('KONIEC_ANOMALII', kinds)
                    self.assertIn('BRAK_DANYCH_API', kinds)
                    self.assertIn('PRZERWANIE_OBSERWACJI', kinds)
                    samples = [row for row in rows if row['typ'] == 'TELEMETRIA']
                    self.assertEqual([row['faza'] for row in samples],
                                     ['PRZED_ANOMALIA', 'W_TRAKCIE_ANOMALII', 'PO_ANOMALII'])
                    self.assertEqual(samples[0]['odpowiedz_api']['data'][0]['metrics']['stan'], 'OK')
                finally:
                    if not window.closing:
                        window.close()
                    limit = time.monotonic() + 5
                    while window.telemetry_worker.is_alive() and time.monotonic() < limit:
                        time.sleep(0.01)


if __name__ == '__main__':
    unittest.main()
