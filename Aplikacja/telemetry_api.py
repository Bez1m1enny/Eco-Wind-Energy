"""Pobieranie danych scenariusza Eco-Wind."""
import json
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit
from project_paths import PROJECT_ROOT
from telemetry_settings import DEFAULT_URL, LOCAL_URL, selected_url, source_id
from local_identity import is_local_simulator
from local_tls import client_context

URL = DEFAULT_URL
ARCHIVE = PROJECT_ROOT / 'dane_archiwalne' / 'scenariusz_7.json'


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


def fetch_telemetry(url=None):
    url = selected_url() if url is None else url
    if url == LOCAL_URL and not is_local_simulator(urlsplit(url).port or 80):
        raise RuntimeError('Lokalny symulator jest niedostępny lub jego port zajmuje inny serwer.')
    options = {'context': client_context()} if url == LOCAL_URL else {}
    with urlopen(url, timeout=5, **options) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get('status') != 'ok' or payload.get('scenario_id') != 'scenariusz_7':
        raise ValueError('Nieprawidłowy status lub scenariusz odpowiedzi')
    if url == LOCAL_URL and (not isinstance(payload.get('simulation'), dict) or
                             payload['simulation'].get('source') != 'lokalny_symulator' or
                             payload['simulation'].get('simulated') is not True):
        raise ValueError('Lokalny serwer nie zwrócił oznaczonych danych symulatora.')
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
    return {**payload, 'data': data, '_source_id': source_id(url)}
