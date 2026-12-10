"""Przyrostowy zapis pełnej telemetrii wokół anomalii z API.

Okna czasu są mierzone zegarem monotonicznym od odbioru odpowiedzi, a nie
czasem pomiaru: ten ostatni pozostaje bez zmian wewnątr danych serwera.
"""

from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from uuid import uuid4


class IncidentTelemetryManager:
    """Zbieraj kontekst, zapisuj osobny JSONL dla każdego incydentu.

    ingest(payload), tick() i close() zwracają listę opisów błędów zapisu.
    Sam brak urządzenia lub flagi nie kończy incydentu. Po błędzie zapisu nie
    powtarzamy częściowo wykonanego zapisu (mógłby dać duplikaty); przy
    najbliższym poprawnym zapisie plik dostaje znacznik niekompletności.
    """

    def __init__(self, directory=None, *, monotonic=None, utcnow=None,
                 window_seconds=300, max_samples=1200):
        if window_seconds <= 0 or max_samples <= 0:
            raise ValueError('Okno i limit próbek muszą być dodatnie.')
        self.directory = Path(directory) if directory is not None else Path(__file__).resolve().parent.parent / 'Incydenty'
        self.monotonic = monotonic or time.monotonic
        self.utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self.window = float(window_seconds)
        self.max_samples = int(max_samples)
        self.started = self.monotonic()
        self.samples = deque()
        self.truncated_until = float('-inf')
        self.incidents = []
        self.active = {}
        self.closed = False

    def _now(self, value=None):
        value = value if value is not None else self.utcnow()
        if value.utcoffset() is None:
            raise ValueError('Czas obserwacji musi zawierać strefę czasową.')
        return value.astimezone(timezone.utc).isoformat()

    def _prune(self, now):
        while self.samples and self.samples[0][0] < now - self.window:
            self.samples.popleft()
        while len(self.samples) > self.max_samples:
            removed = self.samples.popleft()
            self.truncated_until = max(self.truncated_until, removed[0] + self.window)

    @staticmethod
    def _line(kind, observed, **values):
        return {'typ': kind, 'czas_obserwacji_utc': observed, **values}

    def _append(self, incident, lines):
        if not lines:
            return []
        if incident['write_failed']:
            lines = [self._line('BLAD_ZAPISU', self._now(),
                                opis='Poprzedni zapis nie powiódł się lub był częściowy; niekompletny ostatni wiersz usunięto, dane raportu mogą być niepełne.')] + lines
            if not incident['initialized']:
                # Pierwszy zapis mógł zostawić dowolny fragment pliku. Odtwórz
                # identyfikację i początek, jawnie sygnalizując możliwy duplikat.
                recovery = [{**incident['header'], 'odtworzony_po_bledzie': True},
                            {**incident['start_marker'], 'odtworzony_po_bledzie': True,
                             'uwaga': 'Możliwy duplikat po częściowym zapisie; historia może być niepełna.'}]
                lines[1:1] = recovery
            if incident['end_pending']:
                marker = {**incident['end_marker'], 'odtworzony_po_bledzie': True,
                          'uwaga': 'Możliwy duplikat po częściowym zapisie; historia może być niepełna.'}
                lines.insert(1 if incident['initialized'] else 3, marker)
        try:
            # Jeden buforowany zapis dla całej historii przed anomalią.
            text = ''.join(json.dumps(line, ensure_ascii=False, allow_nan=False) + '\n' for line in lines)
            self.directory.mkdir(parents=True, exist_ok=True)
            with incident['path'].open('a+b') as stream:
                stream.seek(0, 2)
                if incident['initialized'] and stream.tell() == 0:
                    # Raport mógł zostać usunięty w trakcie incydentu. Nowy
                    # plik musi mieć identyfikację, ale nie odtwarza usuniętych próbek.
                    observed = self._now()
                    header = {**incident['header'], 'odtworzony_po_usunieciu': True,
                              'warunki_czasowe_spelnione': False, 'liczba_probek_przed': 0,
                              'liczba_bledow_api_przed': 0,
                              'opis': 'Wcześniejszy plik usunięto; zapis wznowiono bez wcześniejszych próbek.'}
                    restored = [header, self._line('POCZATEK_ANOMALII', observed,
                                urzadzenie=incident['device'], odtworzony_po_usunieciu=True)]
                    if incident['end'] is not None and not incident['end_pending']:
                        restored.append(self._line('KONIEC_ANOMALII', observed,
                                                   urzadzenie=incident['device'], odtworzony_po_usunieciu=True))
                    text = ''.join(json.dumps(line, ensure_ascii=False, allow_nan=False) + '\n'
                                   for line in restored) + text
                if incident['write_failed']:
                    self._remove_partial_line(stream)
                stream.write(text.encode('utf-8'))
        except (OSError, ValueError, TypeError) as exc:
            incident['write_failed'] = True
            return [f"{incident['path']}: błąd zapisu raportu (możliwy częściowy zapis): {exc}"]
        incident['write_failed'] = False
        incident['initialized'] = True
        incident['end_pending'] = False
        return []

    @staticmethod
    def _remove_partial_line(stream):
        """Usuń tylko końcowy fragment bez LF po ewentualnym częściowym zapisie."""
        stream.seek(0, 2)
        end = stream.tell()
        if not end:
            return
        stream.seek(-1, 2)
        if stream.read(1) == b'\n':
            return
        position = end
        while position:
            size = min(position, 4096)
            position -= size
            stream.seek(position)
            block = stream.read(size)
            newline = block.rfind(b'\n')
            if newline >= 0:
                stream.truncate(position + newline + 1)
                return
        stream.truncate(0)

    def _telemetry(self, observed, payload, phase):
        return self._line('TELEMETRIA', observed, faza=phase, odpowiedz_api=payload)

    def _new_incident(self, item, now, observed):
        device = item['device_id']
        slug = re.sub(r'[^a-zA-Z0-9_-]+', '_', device)[:60] or 'urzadzenie'
        stamp = datetime.fromisoformat(observed).astimezone().strftime('%Y-%m-%d_%H-%M-%S')
        path = self.directory / f"{stamp}_{slug}_incydent_{uuid4().hex}.jsonl"
        incident = {'device': device, 'path': path, 'end': None, 'write_failed': False,
                    'initialized': False, 'end_pending': False}
        time_window_available = (now - self.started >= self.window and now >= self.truncated_until)
        simulation = item.get('simulation')
        simulated = isinstance(simulation, dict) and simulation.get('simulated') is True
        lines = [self._line('INFORMACJE_O_RAPORCIE', observed,
                            urzadzenie=device, nazwa_urzadzenia=item.get('device_name'),
                            symulacja=simulated,
                            wymagane_sekundy_przed=self.window,
                            warunki_czasowe_spelnione=time_window_available,
                            liczba_probek_przed=sum(problem is None for _, _, _, problem in self.samples),
                            liczba_bledow_api_przed=sum(problem is not None for _, _, _, problem in self.samples),
                            czas_dzialania_przed_sekundy=round(now - self.started, 3),
                            czas_od_pierwszego_wpisu_bufora_sekundy=round(now - self.samples[0][0], 3) if self.samples else 0,
                            historia_ucinana_limitem=now < self.truncated_until,
                            opis='Warunki czasowe nie gwarantują ciągłości próbek. Dane pochodzą tylko z udanych odpowiedzi API. Oryginalne czasy pomiarów znajdują się w odpowiedziach.')]
        lines.extend(self._telemetry(when, payload, 'PRZED_ANOMALIA') if problem is None
                     else self._line('BRAK_DANYCH_API', when, faza='PRZED_ANOMALIA', opis=problem)
                     for _, when, payload, problem in self.samples)
        lines.append(self._line('POCZATEK_ANOMALII', observed, urzadzenie=device,
                                czas_pomiaru=item.get('timestamp'),
                                szczegoly_urzadzenia=item))
        incident['header'] = lines[0]
        incident['start_marker'] = lines[-1]
        self.incidents.append(incident)
        self.active[device] = incident
        return incident, lines

    def ingest(self, payload, *, received_monotonic=None, received_at=None):
        """Zapisz odebraną odpowiedź API i wykryj przejścia jej flag anomalii."""
        if self.closed:
            raise RuntimeError('Rejestr telemetrii został zamknięty.')
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
            raise ValueError('Oczekiwano odpowiedzi API z listą data.')
        # Kopia chroni historię przed modyfikacją słownika przez wywołującego.
        snapshot = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        now = self.monotonic() if received_monotonic is None else received_monotonic
        observed = self._now(received_at)
        self._prune(now)
        errors = self._finish_due(now, observed, inclusive=False)
        batches = {id(incident): [] for incident in self.incidents}
        for item in snapshot['data']:
            if not isinstance(item, dict) or not isinstance(item.get('device_id'), str):
                continue
            device, flag = item['device_id'], item.get('is_anomaly')
            if flag is True and device not in self.active:
                incident, lines = self._new_incident(item, now, observed)
                batches[id(incident)] = lines
            elif flag is False and device in self.active:
                incident = self.active.pop(device)
                incident['end'] = now
                marker = self._line('KONIEC_ANOMALII', observed, urzadzenie=device,
                                    czas_pomiaru=item.get('timestamp'), szczegoly_urzadzenia=item)
                incident['end_marker'] = marker
                incident['end_pending'] = True
                batches[id(incident)].append(marker)
        for incident in self.incidents:
            phase = 'W_TRAKCIE_ANOMALII' if incident['end'] is None else 'PO_ANOMALII'
            batches[id(incident)].append(self._telemetry(observed, snapshot, phase))
            errors.extend(self._append(incident, batches[id(incident)]))
        self.samples.append((now, observed, snapshot, None))
        self._prune(now)
        errors.extend(self._finish_due(now, observed))
        return errors

    def note_error(self, message, *, received_monotonic=None, received_at=None):
        """Oznacz brak próbki API, bez zmiany znanego stanu anomalii."""
        if self.closed:
            raise RuntimeError('Rejestr telemetrii został zamknięty.')
        now = self.monotonic() if received_monotonic is None else received_monotonic
        observed = self._now(received_at)
        self._prune(now)
        errors = self._finish_due(now, observed, inclusive=False)
        problem = str(message)
        for incident in self.incidents:
            phase = 'W_TRAKCIE_ANOMALII' if incident['end'] is None else 'PO_ANOMALII'
            errors.extend(self._append(incident, [self._line('BRAK_DANYCH_API', observed,
                                                           faza=phase, opis=problem)]))
        self.samples.append((now, observed, None, problem))
        self._prune(now)
        errors.extend(self._finish_due(now, observed))
        return errors

    def _finish_due(self, now, observed, *, inclusive=True):
        errors = []
        remaining = []
        for incident in self.incidents:
            elapsed = now - incident['end'] if incident['end'] is not None else None
            if elapsed is not None and (elapsed > self.window or (inclusive and elapsed == self.window)):
                result = self._append(incident, [self._line('KONIEC_OBSERWACJI', observed,
                              urzadzenie=incident['device'], powod='UPLYNELY_5_MINUT_PO_ANOMALII',
                              okres_sekund=self.window,
                              opis='Od zakończenia anomalii upłynął wymagany czas; próbki są dostępne tylko dla udanych odpowiedzi API.')])
                errors.extend(result)
                if result:
                    remaining.append(incident)
            else:
                remaining.append(incident)
        self.incidents = remaining
        return errors

    def tick(self, *, monotonic_at=None, observed_at=None):
        """Zamknij ukończone obserwacje także podczas awarii połączenia."""
        if self.closed:
            return []
        now = self.monotonic() if monotonic_at is None else monotonic_at
        self._prune(now)
        return self._finish_due(now, self._now(observed_at))

    def close(self, reason='ZAMKNIECIE_APLIKACJI'):
        """Oznacz przerwaną obserwację; dotychczasowe dane zostają w pliku."""
        if self.closed:
            return []
        now, observed = self.monotonic(), self._now()
        errors = self._finish_due(now, observed)
        for incident in self.incidents:
            errors.extend(self._append(incident, [self._line('PRZERWANIE_OBSERWACJI', observed,
                          urzadzenie=incident['device'], powod=reason,
                          sekundy_po_koncu_anomalii=round(now - incident['end'], 3) if incident['end'] is not None else None)]))
        self.incidents.clear()
        self.active.clear()
        self.closed = True
        return errors
