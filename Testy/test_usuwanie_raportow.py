"""Usuwanie raportów i dalszy zapis podczas działania SCADA."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
import stat
from types import SimpleNamespace
from unittest.mock import patch

from administracja import AdminApp
from historia_pomiarow import MeasurementHistoryManager
from report_cleanup import _is_link_or_reparse, delete_reports
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


class ReportCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='eco-report-cleanup-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'Raporty'
        self.history = self.root / 'Historia pomiarów'
        self.incidents = self.root / 'Incydenty'
        self.config = self.root / 'Konfiguracja'
        for directory in (self.history, self.incidents, self.config):
            directory.mkdir(parents=True)

    def write(self, relative, text='dane'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def test_deletes_both_types_and_event_log_only(self):
        paths = [self.write('Historia pomiarów/Turbina WT-01/a.jsonl'),
                 self.write('Historia pomiarów/Turbina WT-40/b.JSONL'),
                 self.write('Incydenty/awaria.jsonl'), self.write('Incydenty/incydenty.jsonl')]
        preserved = [self.write('Konfiguracja/konfiguracja.jsonl'),
                     self.write('Incydenty/notatki.txt'), self.write('Historia pomiarów/dane.json')]
        deleted, errors = delete_reports(reports_dir=self.root)
        self.assertEqual((deleted, errors), (4, []))
        self.assertTrue(all(not path.exists() for path in paths))
        self.assertTrue(all(path.exists() for path in preserved))
        self.assertTrue((self.history / 'Turbina WT-01').is_dir())
        self.assertEqual(delete_reports(reports_dir=self.root), (0, []))

    def test_partial_failure_is_reported_without_claiming_full_success(self):
        blocked = self.write('Incydenty/zablokowany.jsonl')
        other = self.write('Historia pomiarów/WT-01/poprawny.jsonl')
        original_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == blocked:
                raise PermissionError('plik używany')
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, 'unlink', unlink):
            deleted, errors = delete_reports(reports_dir=self.root)
        self.assertEqual(deleted, 1)
        self.assertTrue(blocked.exists())
        self.assertFalse(other.exists())
        self.assertEqual(len(errors), 1)
        self.assertIn('zablokowany.jsonl', errors[0])

    def test_selective_cleanup_preserves_other_category_and_configuration(self):
        for category, selected, preserved in (
            ('history', 'Historia pomiarów/WT-01/a.jsonl', 'Incydenty/a.jsonl'),
            ('incidents', 'Incydenty/a.jsonl', 'Historia pomiarów/WT-01/a.jsonl'),
        ):
            with self.subTest(category=category):
                target = self.write(selected)
                other = self.write(preserved)
                config = self.write('Konfiguracja/zachowaj.jsonl')
                self.assertEqual(delete_reports(reports_dir=self.root, category=category), (1, []))
                self.assertFalse(target.exists())
                self.assertTrue(other.exists())
                self.assertTrue(config.exists())
                other.unlink()
        with self.assertRaises(ValueError):
            delete_reports(reports_dir=self.root, category='unknown')

    def test_never_traverses_directory_links(self):
        outside = Path(self.tmp.name) / 'zewnetrzne'
        outside.mkdir()
        protected = outside / 'nie-usuwac.jsonl'
        protected.write_text('ważne', encoding='utf-8')
        link = self.history / 'dowiązanie'
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f'Tworzenie dowiązań jest niedostępne: {exc}')
        deleted, errors = delete_reports(reports_dir=self.root)
        self.assertEqual(deleted, 0)
        self.assertTrue(protected.exists())
        self.assertTrue(errors)

    def test_windows_reparse_points_are_recognized_even_without_symlink_privileges(self):
        normal = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0)
        junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        self.assertFalse(_is_link_or_reparse(normal))
        self.assertTrue(_is_link_or_reparse(junction))
        protected = self.write('Incydenty/zachowaj.jsonl')
        with patch.object(Path, 'lstat', return_value=junction):
            deleted, errors = delete_reports(reports_dir=self.root)
        self.assertEqual(deleted, 0)
        self.assertTrue(errors)
        self.assertTrue(protected.exists())

    def test_active_incident_and_history_continue_with_valid_new_files(self):
        now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        history = MeasurementHistoryManager(self.history, monotonic=lambda: 0.0)
        incidents = IncidentTelemetryManager(self.incidents, monotonic=lambda: 0.0, utcnow=lambda: now)

        def payload(anomaly, value):
            return {'data': [{'device_id': 'wt_01_node', 'is_anomaly': anomaly,
                              'metrics': {'value': value}}]}

        for manager in (history, incidents):
            self.assertEqual(manager.ingest(payload(False, 'usunieta_probka'), received_monotonic=1, received_at=now), [])
            self.assertEqual(manager.ingest(payload(True, 'usunieta_probka'), received_monotonic=2,
                                            received_at=now + timedelta(seconds=1)), [])
        self.assertEqual(delete_reports(reports_dir=self.root), (2, []))
        for manager in (history, incidents):
            self.assertEqual(manager.ingest(payload(True, 'nowa_probka'), received_monotonic=3,
                                            received_at=now + timedelta(seconds=2)), [])
        history_text = next(self.history.rglob('*.jsonl')).read_text(encoding='utf-8')
        incident_text = next(self.incidents.glob('*.jsonl')).read_text(encoding='utf-8')
        lines = [json.loads(line) for line in incident_text.splitlines()]
        self.assertEqual(lines[0]['typ'], 'INFORMACJE_O_RAPORCIE')
        self.assertTrue(lines[0]['odtworzony_po_usunieciu'])
        self.assertFalse(lines[0]['warunki_czasowe_spelnione'])
        self.assertEqual(lines[1]['typ'], 'POCZATEK_ANOMALII')
        self.assertIn('nowa_probka', incident_text)
        self.assertNotIn('usunieta_probka', incident_text)
        self.assertNotIn('usunieta_probka', history_text)

        incidents.ingest(payload(False, 'zakonczona'), received_monotonic=4, received_at=now + timedelta(seconds=3))
        delete_reports(reports_dir=self.root)
        incidents.ingest(payload(False, 'kolejna'), received_monotonic=5, received_at=now + timedelta(seconds=4))
        lines = [json.loads(line) for line in next(self.incidents.glob('*.jsonl')).read_text(encoding='utf-8').splitlines()]
        self.assertEqual([line['typ'] for line in lines[:3]],
                         ['INFORMACJE_O_RAPORCIE', 'POCZATEK_ANOMALII', 'KONIEC_ANOMALII'])
        self.assertNotIn('usunieta_probka', json.dumps(lines))


class ReportCleanupGuiTests(unittest.TestCase):
    def setUp(self):
        patch('administracja.settings.load_settings', return_value={'selected': 'Test', 'servers': {'Test': 'http://127.0.0.1/api'}}).start()
        self.settings_tmp = tempfile.TemporaryDirectory(prefix='eco-report-settings-')
        self.addCleanup(self.settings_tmp.cleanup)
        patch('report_settings.SETTINGS', Path(self.settings_tmp.name) / 'raporty.json').start()
        self.addCleanup(patch.stopall)
        try:
            self.app = AdminApp()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.app.attributes('-alpha', 0)
        self.app.geometry('720x690')
        self.app.update()
        self.addCleanup(self.app.destroy)

    def test_cancel_does_not_remove_anything(self):
        self.assertTrue(self.app.delete_reports_button.winfo_ismapped())
        self.assertLessEqual(self.app.delete_reports_button.winfo_rootx() + self.app.delete_reports_button.winfo_width(),
                             self.app.winfo_rootx() + self.app.winfo_width())
        with patch('administracja.messagebox.askyesno', return_value=False), \
             patch('administracja.delete_reports') as cleanup:
            self.app.delete_reports_button.invoke()
            cleanup.assert_not_called()

    def test_success_and_partial_failure_are_reported(self):
        for result in ((4, []), (2, ['plik zablokowany'])):
            with self.subTest(result=result), patch('administracja.messagebox.askyesno', return_value=True), \
                 patch('administracja.delete_reports', return_value=result) as cleanup, \
                 patch('administracja.messagebox.showinfo') as success, \
                 patch('administracja.messagebox.showwarning') as warning:
                self.app.delete_reports_button.invoke()
                self.assertEqual(str(self.app.delete_reports_button['state']), 'disabled')
                deadline = time.monotonic() + 3
                while str(self.app.delete_reports_button['state']) == 'disabled' and time.monotonic() < deadline:
                    self.app.update()
                    time.sleep(.01)
                cleanup.assert_called_once_with(category='all')
                self.assertEqual(str(self.app.delete_reports_button['state']), 'normal')
                self.assertIn(str(result[0]), self.app.status.get())
                self.assertEqual(success.call_count, 0 if result[1] else 1)
                self.assertEqual(warning.call_count, 1 if result[1] else 0)

    def test_each_button_uses_the_selected_category(self):
        for index, category in enumerate(('all', 'history', 'incidents')):
            with self.subTest(category=category), patch('administracja.messagebox.askyesno', return_value=True), \
                 patch('administracja.delete_reports', return_value=(1, [])) as cleanup, \
                 patch('administracja.messagebox.showinfo'):
                self.assertTrue(self.app.delete_buttons[index].winfo_ismapped())
                self.app.delete_buttons[index].invoke()
                self.assertTrue(all(str(button['state']) == 'disabled' for button in self.app.delete_buttons))
                deadline = time.monotonic() + 3
                while str(self.app.delete_buttons[index]['state']) == 'disabled' and time.monotonic() < deadline:
                    self.app.update()
                    time.sleep(.01)
                cleanup.assert_called_once_with(category=category)
                self.assertTrue(all(str(button['state']) == 'normal' for button in self.app.delete_buttons))

    def test_save_interval_validates_and_persists(self):
        import report_settings
        self.assertEqual(self.app.report_interval.get(), '2')
        self.app.report_interval.set('1,5')
        self.app.save_report_interval()
        self.assertEqual(report_settings.load_interval(), 90)
        with patch('administracja.messagebox.showerror') as error:
            self.app.report_interval.set('0')
            self.app.save_report_interval()
            error.assert_called_once()
        self.assertEqual(report_settings.load_interval(), 90)

    def test_existing_seconds_are_shown_as_minutes_without_losing_precision(self):
        import report_settings
        for seconds in (1, 45, 120, 86400):
            with self.subTest(seconds=seconds):
                report_settings.save_interval(seconds)
                minutes = report_settings.seconds_to_minutes(report_settings.load_interval())
                self.assertEqual(report_settings.minutes_to_seconds(minutes), seconds)


if __name__ == '__main__':
    unittest.main()
