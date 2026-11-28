"""Pobieranie danych scenariusza Eco-Wind."""
import json
from urllib.request import urlopen

URL = 'https://range.nowickiconsulting.com/api/telemetry?scenario=scenariusz_7'


def fetch_telemetry():
    with urlopen(URL, timeout=5) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get('status') != 'ok' or payload.get('scenario_id') != 'scenariusz_7':
        raise ValueError('Nieprawidłowy status lub scenariusz odpowiedzi')
    data = payload.get('data')
    if not isinstance(data, list) or any(not isinstance(item, dict) or not isinstance(item.get('device_id'), str) or not isinstance(item.get('metrics', {}), dict) for item in data):
        raise ValueError('Nieprawidłowa lista urządzeń')
    if len({item['device_id'] for item in data}) != len(data):
        raise ValueError('Powtórzony identyfikator urządzenia')
    return payload
