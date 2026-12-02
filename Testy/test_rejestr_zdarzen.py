import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from Raporty.Konfiguracja import zapisz_zdarzenie


class RejestrZdarzenTests(unittest.TestCase):
    def test_dopisuje_utf8_i_zachowuje_istniejace_wpisy(self):
        with tempfile.TemporaryDirectory() as katalog:
            plik = Path(katalog) / "nowy" / "incydenty.jsonl"
            przed = datetime.now(timezone.utc)
            pierwszy = zapisz_zdarzenie("anomalia", "symulator", "turbina Żółć", "awaria", krok=42, sciezka=plik)
            drugi = zapisz_zdarzenie("incydent", "serwer", "WT-01", "aktywny", czas_zrodla="2026-11-28T14:00:00+00:00", sciezka=plik)
            po = datetime.now(timezone.utc)
            zawartosc = plik.read_text(encoding="utf-8")
            self.assertIn("Żółć", zawartosc)
            self.assertEqual([json.loads(linia) for linia in zawartosc.splitlines()], [pierwszy, drugi])
            czas = datetime.fromisoformat(pierwszy["czas_utc"])
            self.assertEqual(czas.utcoffset(), timedelta(0))
            self.assertLessEqual(przed, czas)
            self.assertLessEqual(czas, po)
            self.assertEqual(pierwszy["krok"], 42)
            self.assertEqual(drugi["czas_zrodla"], "2026-11-28T14:00:00+00:00")

    def test_domyslna_sciezka_niezalezna_od_biezacego_katalogu(self):
        with tempfile.TemporaryDirectory() as katalog, tempfile.TemporaryDirectory() as inny:
            modul = Path(katalog) / "Raporty" / "Konfiguracja" / "logger.py"
            stary = os.getcwd()
            try:
                os.chdir(inny)
                with patch("Raporty.Konfiguracja.logger.__file__", str(modul)):
                    zapisz_zdarzenie("anomalia", "symulator", "WT-01", "aktywny")
            finally:
                os.chdir(stary)
            self.assertTrue((modul.parent.parent / "Incydenty" / "incydenty.jsonl").is_file())
            self.assertFalse((Path(inny) / "incydenty.jsonl").exists())

    def test_blad_zapisu_jest_zglaszany(self):
        with tempfile.TemporaryDirectory() as katalog:
            with self.assertRaises(OSError):
                zapisz_zdarzenie("anomalia", "symulator", "WT-01", "aktywny", sciezka=katalog)

    def test_walidacja_przed_zapisem(self):
        with tempfile.TemporaryDirectory() as katalog:
            plik = Path(katalog) / "dane.jsonl"
            for krok in (-1, True, "1"):
                with self.subTest(krok=krok), self.assertRaises(ValueError):
                    zapisz_zdarzenie("anomalia", "symulator", "WT-01", "aktywny", krok=krok, sciezka=plik)
            with self.assertRaises(ValueError):
                zapisz_zdarzenie("", "symulator", "WT-01", "aktywny", sciezka=plik)
            with self.assertRaises(ValueError):
                zapisz_zdarzenie("anomalia", "symulator", "WT-01", "aktywny", czas_symulacji=datetime.now(), sciezka=plik)
            self.assertFalse(plik.exists())


if __name__ == "__main__":
    unittest.main()
