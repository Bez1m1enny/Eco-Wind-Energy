"""Trwała konfiguracja źródeł API współdzielona przez obie aplikacje."""
import json
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from project_paths import PROJECT_ROOT

DEFAULT_URL = 'https://range.nowickiconsulting.com/api/telemetry?scenario=scenariusz_7'
LEGACY_LOCAL_URL = 'http://127.0.0.1:8765/api/telemetry?scenario=scenariusz_7'
LOCAL_URL = 'https://127.0.0.1:8765/api/telemetry?scenario=scenariusz_7'
LOCAL_NAME = 'Symulator lokalny'
SETTINGS = PROJECT_ROOT / 'ustawienia' / 'serwery.json'


def validate_url(url):
    url = url.strip()
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValueError('Nieprawidłowy adres lub port serwera.') from None
    if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
            or parts.password is not None or any(c.isspace() for c in url) or parts.fragment
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError('Podaj pełny adres HTTP/HTTPS bez hasła, spacji i fragmentu #.')
    return LOCAL_URL if url == LEGACY_LOCAL_URL else url


def load_settings():
    if not SETTINGS.exists():
        return {'selected': 'Domyślny', 'servers': {'Domyślny': DEFAULT_URL}}
    try:
        data = json.loads(SETTINGS.read_text(encoding='utf-8'))
        servers = data['servers']
        if (not isinstance(servers, dict) or not servers or not isinstance(data['selected'], str)
                or data['selected'] not in servers):
            raise ValueError
        for name, url in servers.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(url, str):
                raise ValueError
            servers[name] = validate_url(url)
        return data
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError('Nie można odczytać konfiguracji serwerów. Popraw ją w aplikacji administracyjnej.') from exc


def selected_url():
    data = load_settings()
    return data['servers'][data['selected']]


def source_id(url):
    return hashlib.sha256(url.encode('utf-8')).hexdigest() if url else None


def with_local_profile(data, url=None):
    """Dodaj profil symulatora bez nadpisywania nazw zapisanych przez użytkownika."""
    result = {'selected': data['selected'], 'servers': dict(data['servers'])}
    local_url = LOCAL_URL if url is None else url
    for name, existing_url in result['servers'].items():
        if existing_url == local_url:
            return result, name
    name, number = LOCAL_NAME, 2
    while name in result['servers']:
        name = f'{LOCAL_NAME} ({number})'
        number += 1
    result['servers'][name] = local_url
    return result, name


def save_settings(data):
    # Validate exactly the same shape that the reader accepts before replacing it.
    servers, selected = data['servers'], data['selected']
    if not isinstance(servers, dict) or not servers or selected not in servers:
        raise ValueError('Wybierz jeden z zapisanych serwerów.')
    clean = {}
    for name, url in servers.items():
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise ValueError('Podaj nazwę serwera.')
        clean[name] = validate_url(url)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    path = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=SETTINGS.parent,
                                         delete=False, suffix='.tmp') as stream:
            path = Path(stream.name)
            json.dump({'selected': selected, 'servers': clean}, stream, ensure_ascii=False, indent=2)
        os.replace(path, SETTINGS)
    finally:
        if path is not None and path.exists():
            path.unlink()
