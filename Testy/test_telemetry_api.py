import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from telemetry_api import URL, fetch_telemetry, load_archived_telemetry


class ArchiveTests(unittest.TestCase):
    def test_loads_archive_without_network_and_ignores_invalid_or_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive.json'
            with patch('telemetry_api.ARCHIVE', path):
                self.assertEqual(load_archived_telemetry(), [])
                path.write_text(json.dumps({'scenario_id': 'scenariusz_7', 'data': [
                    {'device_id': 'wt_04_node', 'metrics': {}}]}), encoding='utf-8')
                self.assertEqual(load_archived_telemetry()[0]['device_id'], 'wt_04_node')
                path.write_text('{', encoding='utf-8')
                self.assertEqual(load_archived_telemetry(), [])


class FetchTelemetryTests(unittest.TestCase):
    def setUp(self):
        patcher = patch('telemetry_api.selected_url', return_value=URL)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_response(self, payload):
        return io.BytesIO(json.dumps(payload).encode('utf-8'))

    def fetch(self, payload):
        with patch('telemetry_api.urlopen', return_value=self.make_response(payload)) as request:
            result = fetch_telemetry()
        request.assert_called_once_with(URL, timeout=5)
        return result

    def payload(self, data, **extra):
        return {'status': 'ok', 'scenario_id': 'scenariusz_7',
                'generated_at': '2026-11-28T12:00:00Z', 'data': data, **extra}

    def test_existing_data_list_is_accepted(self):
        devices = [{'device_id': 'wt_01', 'metrics': {'wind_speed': 7.5}}]
        result = self.fetch(self.payload(devices))
        self.assertEqual(result['data'], devices)
        self.assertEqual(result['generated_at'], '2026-11-28T12:00:00Z')

    def test_data_object_with_devices_uses_full_device_list(self):
        first = {'device_id': 'wt_01', 'metrics': {'wind_speed': 7.5}}
        second = {'device_id': 'wt_02', 'metrics': {'wind_speed': 8.2}}
        result = self.fetch(self.payload(first, devices=[first, second]))
        self.assertEqual(result['data'], [first, second])
        self.assertEqual(result['scenario_id'], 'scenariusz_7')

    def test_single_data_object_without_devices_becomes_list(self):
        device = {'device_id': 'wt_01', 'metrics': {'wind_speed': 7.5}}
        result = self.fetch(self.payload(device))
        self.assertEqual(result['data'], [device])

    def test_invalid_payloads_are_rejected(self):
        invalid = [
            {'status': 'error', 'scenario_id': 'scenariusz_7', 'data': []},
            {'status': 'ok', 'scenario_id': 'inny', 'data': []},
            self.payload('invalid'),
            self.payload([{'device_id': 'wt_01', 'metrics': []}]),
            self.payload([{'device_id': 'wt_01'}, {'device_id': 'wt_01'}]),
            self.payload({'metrics': {}}),
            self.payload({'device_id': 'wt_01'}, devices={'device_id': 'wt_01'}),
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.fetch(payload)

    def test_invalid_json_is_rejected(self):
        with patch('telemetry_api.urlopen', return_value=io.BytesIO(b'not json')):
            with self.assertRaises(json.JSONDecodeError):
                fetch_telemetry()

    def test_http_error_and_timeout_propagate(self):
        errors = [HTTPError(URL, 503, 'Service unavailable', None, None),
                  URLError(TimeoutError('timed out')), TimeoutError('timed out')]
        for error in errors:
            with self.subTest(error=error):
                with patch('telemetry_api.urlopen', side_effect=error):
                    with self.assertRaises(type(error)):
                        fetch_telemetry()


if __name__ == '__main__':
    unittest.main()
