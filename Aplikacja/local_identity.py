"""Sprawdzanie tożsamości lokalnego serwera symulacji."""
import json
from urllib.request import urlopen
from local_tls import client_context

SERVICE_ID = 'eco-wind-local-telemetry-simulator'


def is_local_simulator(port=8765, timeout=.5):
    try:
        with urlopen(f'https://127.0.0.1:{port}/api/identity', timeout=timeout, context=client_context()) as response:
            data = json.loads(response.read(4096))
        return isinstance(data, dict) and data.get('service') == SERVICE_ID and data.get('version') == 1
    except (OSError, ValueError, UnicodeError, RuntimeError):
        return False
