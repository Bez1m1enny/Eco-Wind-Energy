"""Trwała historia bieżących pomiarów API, oddzielnie dla urządzeń."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time

from project_paths import PROJECT_ROOT
from devices import DEVICES
import report_settings
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


HISTORY_DIR = PROJECT_ROOT / 'Raporty' / 'Historia pomiarów'
DEVICE_NAMES = dict(DEVICES)


def device_folder(device_id):
    """Stałe, bezpieczne nazwy katalogów, również dla nieznanych urządzeń."""
    if device_id in DEVICE_NAMES:
        return DEVICE_NAMES[device_id]
    slug = re.sub(r'[^a-zA-Z0-9_-]+', '_', device_id).strip('_')[:45] or 'urzadzenie'
    digest = hashlib.sha256(device_id.encode('utf-8')).hexdigest()[:12]
    return f'{slug}_{digest}'


class MeasurementHistoryManager:
    """Dopisuj pełne odczyty do okresowych plików JSON Lines.

    Okresy liczone są od uruchomienia rejestru zegarem monotonicznym. Plik
    powstaje przy pierwszym odczycie w danym okresie, nie dla brakujących danych.
    """
    def __init__(self, directory=None, *, monotonic=None, interval=None):
        self.configured_interval = interval is None
        if interval is None:
            try:
                interval = report_settings.load_interval()
            except ValueError:
                interval = report_settings.DEFAULT_INTERVAL
        if interval <= 0:
            raise ValueError('Okres raportu musi być dodatni.')
        self.directory = Path(directory) if directory is not None else HISTORY_DIR
        self.monotonic = monotonic or time.monotonic
        self.started = self.monotonic()
        self.interval = float(interval)
        self.files = {}
        self.closed = False

    def ingest(self, payload, *, received_monotonic=None, received_at=None):
        if self.closed:
            raise RuntimeError('Historia pomiarów została zamknięta.')
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
            raise ValueError('Oczekiwano odpowiedzi API z listą urządzeń.')
        now = self.monotonic() if received_monotonic is None else received_monotonic
        if self.configured_interval:
            try:
                interval = report_settings.load_interval()
                if interval != self.interval:
                    self.interval = float(interval)
                    self.started = now
                    self.files.clear()
            except ValueError:
                # Zachowaj ostatni poprawny okres przy niedostępnej konfiguracji.
                pass
        observed = received_at if received_at is not None else datetime.now(timezone.utc)
        if observed.utcoffset() is None:
            raise ValueError('Czas odbioru musi zawierać strefę czasową.')
        window = max(0, int((now - self.started) // self.interval))
        source = payload.get('_source_id')
        errors = []
        for record in payload['data']:
            if not isinstance(record, dict) or not isinstance(record.get('device_id'), str) or not record['device_id']:
                continue
            device_id = record['device_id']
            name = device_folder(device_id)
            try:
                line = json.dumps({'czas_odbioru_utc': observed.astimezone(timezone.utc).isoformat(),
                                   'czas_zestawu': payload.get('generated_at'),
                                   'zrodlo_id': source, 'pomiar': record},
                                  ensure_ascii=False, allow_nan=False) + '\n'
                directory = self.directory / name
                directory.mkdir(parents=True, exist_ok=True)
                state = self.files.get(device_id)
                if state is None or state['window'] != window or state['source'] != source:
                    stamp = observed.astimezone().strftime('%Y-%m-%d_%H-%M-%S')
                    stem = f'{stamp}_{name}'
                    number = 1
                    while True:
                        suffix = '' if number == 1 else f'_{number}'
                        path = directory / f'{stem}{suffix}.jsonl'
                        try:
                            with path.open('xb') as stream:
                                stream.write(line.encode('utf-8'))
                            break
                        except FileExistsError:
                            number += 1
                    self.files[device_id] = {'window': window, 'source': source, 'path': path}
                else:
                    with state['path'].open('a+b') as stream:
                        IncidentTelemetryManager._remove_partial_line(stream)
                        stream.seek(0, 2)
                        stream.write(line.encode('utf-8'))
            except (OSError, ValueError, TypeError) as exc:
                errors.append(f'{name}: błąd zapisu historii pomiarów: {exc}')
        return errors

    def tick(self, *, monotonic_at=None, observed_at=None):
        return []

    def note_error(self, message, *, received_monotonic=None, received_at=None):
        # W archiwum są tylko rzeczywiste odczyty, nie wytwarzamy brakujących próbek.
        return []

    def close(self):
        self.closed = True
        return []


class ReportsManager:
    """Wykonuj niezależnie zapisy historii i raportów incydentów."""
    def __init__(self, incident_manager, history_manager):
        self.incidents = incident_manager
        self.history = history_manager

    def _both(self, name, *args, **kwargs):
        errors = []
        for label, manager in (('Historia pomiarów', self.history), ('Incydenty', self.incidents)):
            try:
                errors.extend(f'{label}: {error}' for error in (getattr(manager, name)(*args, **kwargs) or []))
            except Exception as exc:
                errors.append(f'{label}: {type(exc).__name__}: {exc}')
        return errors

    def ingest(self, payload, *, received_monotonic=None, received_at=None):
        return self._both('ingest', payload, received_monotonic=received_monotonic, received_at=received_at)

    def tick(self, *, monotonic_at=None, observed_at=None):
        return self._both('tick', monotonic_at=monotonic_at, observed_at=observed_at)

    def note_error(self, message, *, received_monotonic=None, received_at=None):
        return self._both('note_error', message, received_monotonic=received_monotonic, received_at=received_at)

    def close(self, reason=None):
        errors = []
        for label, manager in (('Historia pomiarów', self.history), ('Incydenty', self.incidents)):
            try:
                result = manager.close(reason=reason) if reason is not None and manager is self.incidents else manager.close()
                errors.extend(f'{label}: {error}' for error in (result or []))
            except Exception as exc:
                errors.append(f'{label}: {type(exc).__name__}: {exc}')
        return errors
