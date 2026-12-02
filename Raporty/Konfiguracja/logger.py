"""Dopisywanie zdarzeń do lokalnego rejestru JSON Lines."""

import json
from datetime import datetime, timezone
from pathlib import Path


def _tekst(wartosc, nazwa):
    if not isinstance(wartosc, str) or not wartosc.strip():
        raise ValueError(f"{nazwa} musi być niepustym tekstem.")
    return wartosc


def _czas(wartosc, nazwa):
    if isinstance(wartosc, datetime):
        if wartosc.utcoffset() is None:
            raise ValueError(f"{nazwa} musi zawierać strefę czasową.")
        return wartosc.isoformat()
    return _tekst(wartosc, nazwa)


def zapisz_zdarzenie(rodzaj, zrodlo, urzadzenie, stan, *, czas_zrodla=None,
                      czas_symulacji=None, krok=None, sciezka=None):
    """Dopisz jeden rekord UTF-8 JSONL i zwróć go; błędy zapisu zgłasza OSError.

    ``czas_utc`` to rzeczywisty czas zapisu, niezależny od czasu symulacji.
    Opcjonalne czasy można przekazać jako tekst albo datetime ze strefą.
    """
    rekord = {
        "czas_utc": datetime.now(timezone.utc).isoformat(),
        "rodzaj": _tekst(rodzaj, "rodzaj"),
        "zrodlo": _tekst(zrodlo, "zrodlo"),
        "urzadzenie": _tekst(urzadzenie, "urzadzenie"),
        "stan": _tekst(stan, "stan"),
    }
    if czas_zrodla is not None:
        rekord["czas_zrodla"] = _czas(czas_zrodla, "czas_zrodla")
    if czas_symulacji is not None:
        rekord["czas_symulacji"] = _czas(czas_symulacji, "czas_symulacji")
    if krok is not None:
        if isinstance(krok, bool) or not isinstance(krok, int) or krok < 0:
            raise ValueError("krok musi być nieujemną liczbą całkowitą.")
        rekord["krok"] = krok

    plik = Path(sciezka) if sciezka is not None else Path(__file__).resolve().parent.parent / "Incydenty" / "incydenty.jsonl"
    plik.parent.mkdir(parents=True, exist_ok=True)
    with plik.open("a", encoding="utf-8", newline="\n") as uchwyt:
        uchwyt.write(json.dumps(rekord, ensure_ascii=False) + "\n")
    return rekord
