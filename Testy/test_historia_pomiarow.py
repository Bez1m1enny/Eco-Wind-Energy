from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from historia_pomiarow import MeasurementHistoryManager, ReportsManager, device_folder
import report_settings
from Raporty.Konfiguracja.pracownik_telemetrii import IncidentTelemetryWorker
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = patch.object(report_settings, 'SETTINGS', self.root / 'ustawienia' / 'raporty.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager = MeasurementHistoryManager(self.root, monotonic=lambda: 1000)
        self.when = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    def ingest(self, seconds, records, source='source-a'):
        return self.manager.ingest({'data': records, '_source_id': source, 'generated_at': 'server-time'},
                                   received_monotonic=1000 + seconds,
                                   received_at=self.when + timedelta(seconds=seconds))

    def read_rows(self, folder):
        files = sorted((self.root / folder).glob('*.jsonl'))
        return files, [[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] for path in files]

    def test_device_folders_and_two_minute_rotation_without_fake_samples(self):
        wt1 = {'device_id': 'wt_01_node', 'timestamp': 'oryginalny-czas', 'metrics': {'power': 2}}
        wt4 = {'device_id': 'wt_04_node', 'metrics': {'power': 4}}
        station = {'device_id': 'substation_gw', 'metrics': {'power': 8}}
        self.assertEqual(self.ingest(0, [wt1, wt4, station]), [])
        self.assertEqual(self.ingest(119.99, [wt1]), [])
        self.assertEqual(self.ingest(120, [wt1, station]), [])
        files, batches = self.read_rows('Turbina WT-01')
        self.assertEqual([len(batch) for batch in batches], [2, 1])
        self.assertIn('Turbina WT-01', files[0].name)
        self.assertRegex(files[0].name, r'^2026-12-01_\d\d-\d\d-\d\d_')
        self.assertEqual(batches[0][0]['pomiar'], wt1)
        self.assertEqual(batches[0][0]['czas_zestawu'], 'server-time')
        self.assertEqual(batches[0][0]['zrodlo_id'], 'source-a')
        self.assertEqual(len(self.read_rows('Turbina WT-04')[0]), 1)
        self.assertEqual(len(self.read_rows('Stacja transformatorowa')[0]), 2)
        self.assertEqual(self.ingest(240, []), [])
        self.assertEqual(len(self.read_rows('Turbina WT-01')[0]), 2)

    def test_restart_and_source_change_never_overwrite_existing_reports(self):
        record = {'device_id': 'wt_01_node', 'metrics': {'power': 1}}
        self.ingest(0, [record])
        self.ingest(0, [record], source='source-b')
        second = MeasurementHistoryManager(self.root, monotonic=lambda: 1000)
        second.ingest({'data': [record], '_source_id': 'source-a'}, received_monotonic=1000, received_at=self.when)
        files, rows = self.read_rows('Turbina WT-01')
        self.assertEqual(len(files), 3)
        self.assertEqual(sorted(row[0]['zrodlo_id'] for row in rows), ['source-a', 'source-a', 'source-b'])

    def test_interval_setting_persists_and_changes_rotation_while_running(self):
        record = {'device_id': 'wt_01_node', 'metrics': {'power': 1}}
        self.ingest(0, [record])
        self.ingest(10, [record])
        self.assertEqual(report_settings.save_interval('30'), 30)
        self.ingest(11, [record])
        self.ingest(40, [record])
        self.ingest(41, [record])
        files, batches = self.read_rows('Turbina WT-01')
        self.assertEqual([len(batch) for batch in batches], [2, 2, 1])
        self.assertEqual(len(files), 3)
        restarted = MeasurementHistoryManager(self.root, monotonic=lambda: 2000)
        self.assertEqual(restarted.interval, 30)
        report_settings.SETTINGS.write_text('{bad json', encoding='utf-8')
        self.ingest(42, [record])
        self.assertEqual(self.manager.interval, 30)
        self.assertEqual(len(self.read_rows('Turbina WT-01')[0]), 3)

    def test_invalid_intervals_do_not_overwrite_configuration(self):
        report_settings.save_interval(60)
        for value in ('0', '-1', '1.5', '86401', '', True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                report_settings.save_interval(value)
            self.assertEqual(report_settings.load_interval(), 60)

    def test_unknown_device_ids_are_safe_and_distinct(self):
        identifiers = ['../CON', 'CON', 'a/b', 'a\\b', 'żółć']
        names = [device_folder(device) for device in identifiers]
        self.assertEqual(len(names), len(set(name.lower() for name in names)))
        for value in names:
            self.assertNotIn('/', value)
            self.assertNotIn('\\', value)
            self.assertNotIn('..', value)
        self.assertEqual(self.ingest(0, [{'device_id': device, 'metrics': {}} for device in identifiers]), [])
        self.assertEqual(len(list(self.root.iterdir())), len(identifiers))

    def test_worker_drains_history_and_incident_reports_before_close(self):
        incident_dir = self.root / 'incidents'
        history_dir = self.root / 'history'
        reports = ReportsManager(IncidentTelemetryManager(incident_dir), MeasurementHistoryManager(history_dir))
        worker = IncidentTelemetryWorker(reports)
        for flag, value in [(False, 1), (True, 2), (False, 3)]:
            worker.submit({'data': [{'device_id': 'wt_01_node', 'is_anomaly': flag, 'metrics': {'power': value}}]})
        worker.stop()
        deadline = time.monotonic() + 5
        while worker.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(worker.is_alive())
        self.assertTrue(worker.errors.empty())
        history = next(history_dir.rglob('*.jsonl'))
        rows = [json.loads(line) for line in history.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([row['pomiar']['metrics']['power'] for row in rows], [1, 2, 3])
        incident = next(incident_dir.glob('*.jsonl'))
        kinds = [json.loads(line)['typ'] for line in incident.read_text(encoding='utf-8').splitlines()]
        self.assertIn('POCZATEK_ANOMALII', kinds)
        self.assertIn('KONIEC_ANOMALII', kinds)
        self.assertIn('PRZERWANIE_OBSERWACJI', kinds)

    def test_one_report_failure_does_not_prevent_other_report(self):
        bad_path = self.root / 'not-a-directory'
        bad_path.write_text('file', encoding='utf-8')
        manager = ReportsManager(IncidentTelemetryManager(self.root / 'incidents'), MeasurementHistoryManager(bad_path))
        errors = manager.ingest({'data': [{'device_id': 'wt_01_node', 'is_anomaly': True, 'metrics': {}}]})
        self.assertTrue(any('Historia pomiarów' in error for error in errors))
        self.assertEqual(len(list((self.root / 'incidents').glob('*.jsonl'))), 1)
        manager.close()


if __name__ == '__main__':
    unittest.main()
