"""Pobieranie danych scenariusza Eco-Wind."""
import json
from pathlib import Path
from urllib.request import urlopen

URL = 'https://range.nowickiconsulting.com/api/telemetry?scenario=scenariusz_7'
ARCHIVE = Path(__file__).resolve().parent / 'dane_archiwalne' / 'scenariusz_7.json'


def load_archived_telemetry():
    """Odczytaj poprzedni zestaw; wynik nie jest bieżącą telemetrią."""
    try:
        with ARCHIVE.open(encoding='utf-8-sig') as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict) or payload.get('scenario_id') != 'scenariusz_7':
            return []
        records = payload.get('data')
        if (not isinstance(records, list) or
                any(not isinstance(item, dict) or not isinstance(item.get('device_id'), str)
                    or not item['device_id'] or not isinstance(item.get('metrics', {}), dict)
                    for item in records) or
                len({item['device_id'] for item in records}) != len(records)):
            return []
        return records
    except (OSError, ValueError):
        return []


def fetch_telemetry():
    with urlopen(URL, timeout=5) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get('status') != 'ok' or payload.get('scenario_id') != 'scenariusz_7':
        raise ValueError('Nieprawidłowy status lub scenariusz odpowiedzi')
    data = payload.get('data')
    # API występuje w dwóch wariantach: historyczna lista w data lub
    # pojedynczy odczyt w data oraz pełna lista urządzeń w devices.
    if isinstance(data, dict):
        data = payload.get('devices', [data])
    if not isinstance(data, list) or any(not isinstance(item, dict) or not isinstance(item.get('device_id'), str) or not isinstance(item.get('metrics', {}), dict) for item in data):
        raise ValueError('Nieprawidłowa lista urządzeń')
    if len({item['device_id'] for item in data}) != len(data):
        raise ValueError('Powtórzony identyfikator urządzenia')
    # Reszta aplikacji korzysta z jednolitej listy, niezależnie od wariantu API.
    return {**payload, 'data': data}
