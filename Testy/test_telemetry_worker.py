"""Testy kolejki telemetrii: bez Tk, sieci i plików użytkownika."""
from datetime import datetime
import json
from pathlib import Path
from queue import Empty
import tempfile
from threading import Event, get_ident
import time
import unittest

from Raporty.Konfiguracja.pracownik_telemetrii import IncidentTelemetryWorker
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


class FakeManager:
    def __init__(self):
        self.calls = []
        self.started = Event()
        self.release = Event()
        self.ticked = Event()
        self.closed = Event()
        self.block = False
        self.fail = False

    def ingest(self, payload, *, received_monotonic, received_at):
        self.calls.append(('ingest', payload, received_monotonic, received_at, get_ident()))
        self.started.set()
        if self.block and not self.release.wait(3):
            raise RuntimeError('test timeout')
        if self.fail and payload['number'] == 1:
            return ['dysk niedostępny']
        if self.fail and payload['number'] == 2:
            raise OSError('brak miejsca')
        return []

    def note_error(self, message, *, received_monotonic, received_at):
        self.calls.append(('note_error', message, received_monotonic, received_at, get_ident()))
        return []

    def tick(self, *, monotonic_at, observed_at):
        self.calls.append(('tick', monotonic_at, observed_at, get_ident()))
        self.ticked.set()
        return []

    def close(self):
        self.calls.append(('close', get_ident()))
        self.closed.set()
        return []


class TelemetryWorkerTests(unittest.TestCase):
    def finish(self, worker, manager):
        worker.stop()
        self.assertTrue(manager.closed.wait(3), 'Wątek nie zakończył zapisu')
        worker._thread.join(1)
        self.assertFalse(worker.is_alive())

    def test_order_snapshot_receipt_time_and_nonblocking_stop(self):
        manager = FakeManager()
        manager.block = True
        worker = IncidentTelemetryWorker(manager, tick_interval=10)
        self.addCleanup(manager.release.set)
        before = time.monotonic()
        self.assertTrue(worker.submit({'number': 1}))
        self.assertTrue(manager.started.wait(2))
        second = {'number': 2, 'metrics': {'power': 17}}
        self.assertTrue(worker.record_error('timeout'))
        self.assertTrue(worker.submit(second))
        after = time.monotonic()
        second['metrics']['power'] = 99
        start = time.monotonic()
        worker.stop()
        worker.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertFalse(worker.submit({'number': 3}))
        self.assertFalse(worker.record_error('ignored'))
        manager.release.set()
        self.finish(worker, manager)
        self.assertEqual([call[0] for call in manager.calls],
                         ['ingest', 'note_error', 'ingest', 'close'])
        self.assertEqual(manager.calls[2][1]['metrics']['power'], 17)
        for call in manager.calls[:3]:
            self.assertLessEqual(before, call[2])
            self.assertLessEqual(call[2], after)
            self.assertIsInstance(call[3], datetime)
            self.assertIsNotNone(call[3].utcoffset())
            self.assertNotEqual(call[4], get_ident())

    def test_errors_and_exceptions_are_reported_without_stopping(self):
        manager = FakeManager()
        manager.fail = True
        worker = IncidentTelemetryWorker(manager, tick_interval=10)
        for number in (1, 2, 3):
            self.assertTrue(worker.submit({'number': number}))
        self.finish(worker, manager)
        self.assertEqual([x[1]['number'] for x in manager.calls if x[0] == 'ingest'], [1, 2, 3])
        self.assertIn('dysk niedostępny', worker.errors.get_nowait())
        self.assertIn('brak miejsca', worker.errors.get_nowait())
        with self.assertRaises(Empty):
            worker.errors.get_nowait()

    def test_idle_tick_and_no_tick_before_queued_responses(self):
        manager = FakeManager()
        manager.block = True
        worker = IncidentTelemetryWorker(manager, tick_interval=0.03)
        self.addCleanup(manager.release.set)
        worker.submit({'number': 1})
        self.assertTrue(manager.started.wait(2))
        worker.submit({'number': 2})
        time.sleep(0.08)
        manager.release.set()
        self.assertTrue(manager.ticked.wait(2))
        self.finish(worker, manager)
        kinds = [call[0] for call in manager.calls]
        self.assertEqual(kinds[:3], ['ingest', 'ingest', 'tick'])
        tick = next(call for call in manager.calls if call[0] == 'tick')
        self.assertGreaterEqual(tick[1], manager.calls[1][2])
        self.assertIsNotNone(tick[2].utcoffset())

    def test_tick_failure_is_reported_and_worker_keeps_running(self):
        manager = FakeManager()
        calls = []

        def tick(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise OSError('błąd tick')
            manager.ticked.set()
            return ['zapis tick nie powiódł się']

        manager.tick = tick
        worker = IncidentTelemetryWorker(manager, tick_interval=0.02)
        self.assertTrue(manager.ticked.wait(2))
        self.finish(worker, manager)
        self.assertIn('błąd tick', worker.errors.get_nowait())
        self.assertIn('zapis tick nie powiódł się', worker.errors.get_nowait())

    def test_interval_must_be_positive(self):
        with self.assertRaises(ValueError):
            IncidentTelemetryWorker(FakeManager(), tick_interval=0)

    def test_real_manager_receives_complete_ordered_data_and_interruption(self):
        def payload(active, power):
            return {'data': [{'device_id': 'wt_01', 'is_anomaly': active,
                              'timestamp': '2026-11-28T12:00:00Z',
                              'metrics': {'power': power, 'state': 'on'}}]}

        with tempfile.TemporaryDirectory() as directory:
            manager = IncidentTelemetryManager(directory)
            worker = IncidentTelemetryWorker(manager, tick_interval=10)
            worker.submit(payload(False, 1))
            worker.submit(payload(True, 2))
            worker.record_error('timeout')
            worker.submit(payload(False, 3))
            worker.stop()
            worker._thread.join(3)
            self.assertFalse(worker.is_alive())
            self.assertTrue(worker.errors.empty())
            paths = list(Path(directory).glob('*.jsonl'))
            self.assertEqual(len(paths), 1)
            lines = [json.loads(line) for line in paths[0].read_text(encoding='utf-8').splitlines()]
            kinds = [line['typ'] for line in lines]
            self.assertLess(kinds.index('POCZATEK_ANOMALII'), kinds.index('BRAK_DANYCH_API'))
            self.assertLess(kinds.index('BRAK_DANYCH_API'), kinds.index('KONIEC_ANOMALII'))
            self.assertEqual(kinds[-1], 'PRZERWANIE_OBSERWACJI')
            telemetry = [line for line in lines if line['typ'] == 'TELEMETRIA']
            self.assertEqual([line['odpowiedz_api']['data'][0]['metrics']['power']
                              for line in telemetry], [1, 2, 3])
            self.assertEqual(telemetry[-1]['odpowiedz_api']['data'][0]['metrics']['state'], 'on')


if __name__ == '__main__':
    unittest.main()
