import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


class Clock:
    def __init__(self):
        self.value = 0

    def monotonic(self):
        return self.value

    def utcnow(self):
        return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=self.value)


def payload(*flags):
    return {'status': 'ok', 'scenario_id': 'scenariusz_7', 'generated_at': 'czas_serwera',
            'data': [{'device_id': name, 'device_name': name.upper(), 'is_anomaly': flag,
                      'timestamp': f'oryginalny_{name}', 'metrics': {'wartosc': 12},
                      'dodatkowe_pole': ['pełna', 'próbka']} for name, flag in flags]}


class IncidentTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.manager = IncidentTelemetryManager(self.tmp.name, monotonic=self.clock.monotonic,
                                                utcnow=self.clock.utcnow)

    def read(self):
        return {p: [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines()]
                for p in Path(self.tmp.name).glob('*.jsonl')}

    def test_pelna_historia_i_piec_minut_po_zakonczeniu(self):
        before = payload(('a', False), ('b', False))
        self.manager.ingest(before)
        self.clock.value = 299
        self.manager.ingest(before)
        self.clock.value = 300
        anomaly = payload(('a', True), ('b', False))
        self.assertEqual([], self.manager.ingest(anomaly))
        lines = next(iter(self.read().values()))
        self.assertTrue(lines[0]['warunki_czasowe_spelnione'])
        self.assertEqual(['PRZED_ANOMALIA', 'PRZED_ANOMALIA', 'W_TRAKCIE_ANOMALII'],
                         [line['faza'] for line in lines if line['typ'] == 'TELEMETRIA'])
        self.assertEqual(anomaly, lines[-1]['odpowiedz_api'])
        before['data'][0]['metrics']['wartosc'] = -1
        self.assertEqual(12, lines[1]['odpowiedz_api']['data'][0]['metrics']['wartosc'])
        self.clock.value = 301
        self.manager.ingest(payload(('a', False), ('b', False)))
        self.clock.value = 600
        self.manager.tick()
        self.assertNotEqual('KONIEC_OBSERWACJI', next(iter(self.read().values()))[-1]['typ'])
        self.clock.value = 601
        self.manager.tick()
        lines = next(iter(self.read().values()))
        self.assertEqual('KONIEC_OBSERWACJI', lines[-1]['typ'])
        self.assertTrue(any(line.get('faza') == 'PO_ANOMALII' for line in lines))

    def test_anomalia_od_startu_brak_flagi_i_przerwanie(self):
        self.manager.ingest(payload(('a', True)))
        self.clock.value = 10
        self.manager.ingest({'data': [{'device_id': 'a'}]})
        self.manager.ingest({'data': []})
        lines = next(iter(self.read().values()))
        self.assertFalse(lines[0]['warunki_czasowe_spelnione'])
        self.assertNotIn('KONIEC_ANOMALII', [line['typ'] for line in lines])
        self.manager.close()
        self.assertEqual('PRZERWANIE_OBSERWACJI', next(iter(self.read().values()))[-1]['typ'])
        self.assertEqual([], self.manager.close())

    def test_nakladajace_sie_i_ponowna_anomalia(self):
        self.manager.ingest(payload(('a', True), ('b', True)))
        self.clock.value = 1
        self.manager.ingest(payload(('a', False), ('b', True)))
        self.clock.value = 2
        self.manager.ingest(payload(('a', True), ('b', True)))
        files = self.read()
        self.assertEqual(3, len(files))
        for lines in files.values():
            for line in lines:
                if line['typ'] == 'TELEMETRIA':
                    self.assertEqual({'a', 'b'}, {i['device_id'] for i in line['odpowiedz_api']['data']})
        self.assertEqual(2, sum(lines[0]['urzadzenie'] == 'a' for lines in files.values()))

    def test_limit_bufora_jest_jawny(self):
        manager = IncidentTelemetryManager(self.tmp.name, monotonic=self.clock.monotonic,
                                           utcnow=self.clock.utcnow, max_samples=2)
        for t in (0, 100, 200):
            self.clock.value = t
            manager.ingest(payload(('a', False)))
        self.clock.value = 250
        manager.ingest(payload(('a', True)))
        info = next(iter(self.read().values()))[0]
        self.assertTrue(info['historia_ucinana_limitem'])
        self.assertFalse(info['warunki_czasowe_spelnione'])
        self.assertEqual(2, info['liczba_probek_przed'])

    def test_blad_pliku_uwidoczniony_i_nie_przerywa_innych_incydentow(self):
        self.manager.ingest(payload(('a', True), ('b', True)))
        real_open = Path.open
        a_path = next(p for p in self.read() if '_a_' in p.name)
        def open_side_effect(path, *args, **kwargs):
            if path == a_path:
                raise OSError('brak dostępu')
            return real_open(path, *args, **kwargs)
        with patch.object(Path, 'open', open_side_effect):
            errors = self.manager.ingest(payload(('a', True), ('b', True)))
        self.assertEqual(1, len(errors))
        self.assertIn('brak dostępu', errors[0])
        self.manager.ingest(payload(('a', True), ('b', True)))
        self.assertIn('BLAD_ZAPISU', [line['typ'] for line in self.read()[a_path]])

    def test_czas_odebrania_jest_zachowany_mimo_opoznienia_przetwarzania(self):
        self.clock.value = 50
        received = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)
        self.manager.ingest(payload(('a', True)), received_monotonic=1, received_at=received)
        lines = next(iter(self.read().values()))
        self.assertEqual(received.isoformat(), lines[0]['czas_obserwacji_utc'])
        self.assertEqual('oryginalny_a', lines[-1]['odpowiedz_api']['data'][0]['timestamp'])

    def test_blad_api_widoczny_w_historii_i_po_anomalii(self):
        self.manager.note_error('timeout przed')
        self.clock.value = 1
        self.manager.ingest(payload(('a', True)))
        self.manager.note_error('timeout podczas')
        lines = next(iter(self.read().values()))
        self.assertEqual(1, lines[0]['liczba_bledow_api_przed'])
        self.assertEqual(['PRZED_ANOMALIA', 'W_TRAKCIE_ANOMALII'],
                         [line['faza'] for line in lines if line['typ'] == 'BRAK_DANYCH_API'])
        self.assertNotIn('KONIEC_ANOMALII', [line['typ'] for line in lines])

    def test_blad_znacznika_konca_jest_ponawiany(self):
        self.manager.ingest(payload(('a', True)))
        self.manager.ingest(payload(('a', False)))
        self.clock.value = 300
        with patch.object(Path, 'open', side_effect=OSError('awaria')):
            self.assertEqual(1, len(self.manager.tick()))
        self.assertEqual(1, len(self.manager.incidents))
        self.manager.tick()
        lines = next(iter(self.read().values()))
        self.assertEqual('KONIEC_OBSERWACJI', lines[-1]['typ'])
        self.assertEqual('BLAD_ZAPISU', lines[-2]['typ'])

    def test_probka_dokladnie_piec_minut_po_jest_zapisana(self):
        self.manager.ingest(payload(('a', True)))
        self.manager.ingest(payload(('a', False)))
        self.clock.value = 300
        self.manager.ingest(payload(('a', False)))
        lines = next(iter(self.read().values()))
        self.assertEqual('KONIEC_OBSERWACJI', lines[-1]['typ'])
        self.assertEqual('PO_ANOMALII', lines[-2]['faza'])
        self.assertEqual(self.clock.utcnow().isoformat(), lines[-2]['czas_obserwacji_utc'])

    def test_nowy_raport_po_uplynieciu_okna_poprzedniego(self):
        self.manager.ingest(payload(('a', True)))
        self.manager.ingest(payload(('a', False)))
        self.clock.value = 301
        self.manager.ingest(payload(('a', True)))
        files = list(self.read().values())
        self.assertEqual(2, len(files))
        self.assertEqual(1, sum(lines[-1]['typ'] == 'KONIEC_OBSERWACJI' for lines in files))

    def test_pierwszy_zapis_po_awarii_odtwarza_poczatek_incydentu(self):
        start = self.clock.utcnow().isoformat()
        with patch.object(Path, 'open', side_effect=OSError('pełny dysk')):
            self.assertEqual(1, len(self.manager.ingest(payload(('a', True)))))
        self.clock.value = 1
        self.manager.ingest(payload(('a', True)))
        lines = next(iter(self.read().values()))
        self.assertEqual('BLAD_ZAPISU', lines[0]['typ'])
        marker = next(line for line in lines if line['typ'] == 'POCZATEK_ANOMALII')
        self.assertEqual(start, marker['czas_obserwacji_utc'])
        self.assertEqual('a', marker['urzadzenie'])
        self.assertTrue(marker['odtworzony_po_bledzie'])
        self.assertIn('Możliwy duplikat', marker['uwaga'])

    def test_awaria_podczas_konca_odtwarza_koniec_i_naprawia_urwany_wiersz(self):
        self.manager.ingest(payload(('a', True)))
        path = next(iter(self.read()))
        self.clock.value = 7
        expected_time = self.clock.utcnow().isoformat()
        with patch.object(Path, 'open', side_effect=OSError('pełny dysk')):
            self.assertEqual(1, len(self.manager.ingest(payload(('a', False)))))
        # Symuluj także przerwanie w środku wielobajtowego znaku UTF-8.
        with path.open('ab') as stream:
            stream.write(b'{"urwany": "\xc4')
        self.clock.value = 8
        self.assertEqual([], self.manager.ingest(payload(('a', False))))
        lines = self.read()[path]
        end = next(line for line in lines if line['typ'] == 'KONIEC_ANOMALII')
        self.assertEqual('a', end['urzadzenie'])
        self.assertEqual(expected_time, end['czas_obserwacji_utc'])
        self.assertTrue(end['odtworzony_po_bledzie'])
        self.assertIn('Możliwy duplikat', end['uwaga'])
        self.assertTrue(any(line['typ'] == 'BLAD_ZAPISU' for line in lines))
        self.assertEqual('TELEMETRIA', lines[-1]['typ'])


if __name__ == '__main__':
    unittest.main()
