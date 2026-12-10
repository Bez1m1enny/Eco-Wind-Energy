"""Trwałe ustawienia czasu tworzenia raportów pomiarowych."""
import json
import os
from pathlib import Path
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from project_paths import PROJECT_ROOT

SETTINGS = PROJECT_ROOT / 'ustawienia' / 'raporty.json'
DEFAULT_INTERVAL = 120
MIN_INTERVAL = 1
MAX_INTERVAL = 86400


def seconds_to_minutes(seconds):
    """Pokaż również wcześniej ustawione części minuty, bez zmiany okresu."""
    return format(Decimal(seconds) / 60, '.10f').rstrip('0').rstrip('.')


def minutes_to_seconds(value):
    try:
        minutes = Decimal(str(value).strip().replace(',', '.'))
        seconds = minutes * 60
        if not seconds.is_finite() or not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
            raise ValueError
        return int(seconds.to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Podaj czas w minutach od 1/60 do 1440.') from None


def validate_interval(value):
    if isinstance(value, bool) or not str(value).strip().isdigit():
        raise ValueError('Podaj pełną liczbę sekund od 1 do 86400.')
    seconds = int(str(value).strip())
    if not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
        raise ValueError('Podaj pełną liczbę sekund od 1 do 86400.')
    return seconds


def load_interval():
    try:
        data = json.loads(SETTINGS.read_text(encoding='utf-8'))
        return validate_interval(data['history_interval_seconds'])
    except FileNotFoundError:
        return DEFAULT_INTERVAL
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError('Nie można odczytać ustawień raportów.') from exc


def save_interval(value):
    seconds = validate_interval(value)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=SETTINGS.parent,
                                         delete=False, suffix='.tmp') as stream:
            temp = Path(stream.name)
            json.dump({'history_interval_seconds': seconds}, stream, ensure_ascii=False, indent=2)
        os.replace(temp, SETTINGS)
    finally:
        if temp is not None and temp.exists():
            temp.unlink()
    return seconds
