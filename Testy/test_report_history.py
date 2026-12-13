"""Testy przeglądania zapisanych raportów historii pomiarów."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
import time
import unittest
from unittest.mock import patch

from report_history import list_reports, load_report
from report_history_panel import ReportHistoryPanel


class ReportHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='eco-report-history-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'Historia pomiarów'

    def test_lists_jsonl_reports_by_newest_and_ignores_other_files(self):
        old = self.root / 'Turbina WT-01' / 'stary.jsonl'
        new = self.root / 'Stacja transformatorowa' / 'nowy.JSONL'
        old.parent.mkdir(parents=True)
        new.parent.mkdir(parents=True)
        old.write_text('{"pomiar": 1}\n', encoding='utf-8')
        new.write_text('{"pomiar": 2}\n', encoding='utf-8')
        (old.parent / 'nie-raport.json').write_text('{}', encoding='utf-8')
        os.utime(old, (10, 10))
        os.utime(new, (20, 20))

        reports, errors = list_reports(self.root)

        self.assertEqual(errors, [])
        self.assertEqual([report['name'] for report in reports], ['nowy.JSONL', 'stary.jsonl'])
        self.assertEqual(reports[0]['device'], 'Stacja transformatorowa')
        self.assertTrue(all(report['path'].is_file() for report in reports))

    def test_missing_history_directory_is_an_empty_history(self):
        self.assertEqual(list_reports(self.root), ([], []))

    def test_reads_valid_rows_and_reports_malformed_lines(self):
        report = self.root / 'Turbina WT-01' / 'raport.jsonl'
        report.parent.mkdir(parents=True)
        report.write_text('{"czas": "12:00"}\n{błędny json}\n{"czas": "12:01"}\n', encoding='utf-8')

        rows, errors = load_report(report, directory=self.root)

        self.assertEqual(rows, [{'czas': '12:00'}, {'czas': '12:01'}])
        self.assertEqual(len(errors), 1)
        self.assertIn('Linia 2', errors[0])

    def test_detects_anomaly_only_from_true_measurement_flags(self):
        anomalous = self.root / 'Turbina WT-01' / 'anomalie.jsonl'
        normal = self.root / 'Turbina WT-04' / 'bez-anomalii.jsonl'
        anomalous.parent.mkdir(parents=True)
        normal.parent.mkdir(parents=True)
        anomalous.write_text(
            '{"pomiar": {"is_anomaly": false}}\n'
            '{"pomiar": {"is_anomaly": true}}\n', encoding='utf-8')
        normal.write_text(
            '{"pomiar": {"is_anomaly": false}}\n'
            '{"pomiar": {"is_anomaly": "true"}}\n'
            '{"pomiar": {}}\n', encoding='utf-8')

        reports, errors = list_reports(self.root)

        self.assertEqual(errors, [])
        by_name = {report['name']: report['has_anomaly'] for report in reports}
        self.assertEqual(by_name, {'anomalie.jsonl': True, 'bez-anomalii.jsonl': False})

    def test_rejects_paths_outside_the_history_directory(self):
        outside = Path(self.tmp.name) / 'poza.jsonl'
        outside.write_text('{}\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'poza katalogiem'):
            load_report(outside, directory=self.root)

    def test_ui_lists_reports_and_shows_selected_report(self):
        report = {'path': self.root / 'Turbina WT-01' / 'raport.jsonl',
                  'name': 'raport.jsonl', 'device': 'Turbina WT-01',
                  'modified_at': '2026-12-01 12:00:00', 'modified_timestamp': 1,
                  'has_anomaly': False}
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        root.withdraw()
        self.addCleanup(root.destroy)
        panel = ReportHistoryPanel(root)
        panel.pack(fill='both', expand=True)
        self.addCleanup(panel.destroy)
        with patch('report_history_panel.list_reports', return_value=([report], [])), \
             patch('report_history_panel.load_report', return_value=([{'pomiar': {'power': 3}}], [])):
            panel.refresh()
            deadline = time.monotonic() + 3
            while not panel.tree.get_children() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual(len(panel.tree.get_children()), 1)
            item = panel.tree.get_children()[0]
            self.assertIn('raport.jsonl', panel.tree.item(item, 'values'))
            panel.tree.selection_set(item)
            panel._select_report()
            deadline = time.monotonic() + 3
            while 'power' not in panel.preview.get('1.0', 'end') and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertIn('"power": 3', panel.preview.get('1.0', 'end'))

    def test_ui_highlights_only_reports_with_detected_anomalies(self):
        reports = [
            {'path': self.root / 'Turbina WT-01' / 'anomalia.jsonl',
             'name': 'anomalia.jsonl', 'device': 'Turbina WT-01',
             'modified_at': '2026-12-01 12:00:00', 'modified_timestamp': 2,
             'has_anomaly': True},
            {'path': self.root / 'Turbina WT-04' / 'normalny.jsonl',
             'name': 'normalny.jsonl', 'device': 'Turbina WT-04',
             'modified_at': '2026-12-01 11:00:00', 'modified_timestamp': 1,
             'has_anomaly': False},
        ]
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        root.withdraw()
        self.addCleanup(root.destroy)
        panel = ReportHistoryPanel(root)
        panel.pack(fill='both', expand=True)
        self.addCleanup(panel.destroy)
        with patch('report_history_panel.list_reports', return_value=(reports, [])):
            panel.refresh()
            deadline = time.monotonic() + 3
            while len(panel.tree.get_children()) < 2 and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertEqual(panel.tree.item('0', 'tags'), ('anomaly',))
            self.assertFalse(panel.tree.item('1', 'tags'))
            self.assertEqual(str(panel.tree.tag_configure('anomaly', 'foreground')), '#b42318')


if __name__ == '__main__':
    unittest.main()
