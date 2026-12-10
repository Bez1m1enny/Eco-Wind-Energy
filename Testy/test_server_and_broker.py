import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from queue import Queue

import telemetry_settings as settings
from local_broker import LocalBroker
from local_tls import client_context
from mqtt_sender import mqtt
from app import EcoWindApp
from administracja import AdminApp
from Raporty.Konfiguracja.pracownik_telemetrii import IncidentTelemetryWorker
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager


class SettingsTests(unittest.TestCase):
    def test_existing_local_profile_migrates_to_https_without_losing_selection(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(settings, 'SETTINGS', Path(directory) / 'servers.json'):
            old = {'selected': 'Lokalny', 'servers': {'Lokalny': settings.LEGACY_LOCAL_URL,
                                                       'Inny': 'https://example.test/api'}}
            settings.SETTINGS.write_text(json.dumps(old), encoding='utf-8')
            migrated = settings.load_settings()
            self.assertEqual(migrated['selected'], 'Lokalny')
            self.assertEqual(migrated['servers']['Lokalny'], settings.LOCAL_URL)
            self.assertEqual(migrated['servers']['Inny'], old['servers']['Inny'])
            self.assertEqual(json.loads(settings.SETTINGS.read_text(encoding='utf-8')), old)
            settings.save_settings(migrated)
            self.assertEqual(settings.selected_url(), settings.LOCAL_URL)

    def test_select_persist_and_validate(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(settings, 'SETTINGS', Path(directory) / 'servers.json'):
            self.assertEqual(settings.selected_url(), settings.DEFAULT_URL)
            data = {'selected': 'Serwer 2', 'servers': {'Serwer 2': 'https://example.test/api?scenario=scenariusz_7'}}
            settings.save_settings(data)
            self.assertEqual(settings.load_settings(), data)
            self.assertEqual(settings.selected_url(), data['servers']['Serwer 2'])
            for url in ['file:///tmp/test', 'https://user:secret@example.com/', 'http://example.com:99999/', 'https://example.com/#fragment']:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    settings.validate_url(url)
            settings.SETTINGS.write_text('{', encoding='utf-8')
            with self.assertRaises(ValueError):
                settings.selected_url()

    def test_admin_saves_and_switches_named_servers(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(settings, 'SETTINGS', Path(directory) / 'servers.json'):
            window = AdminApp()
            window.withdraw()
            try:
                window.name.set('Zapasowy')
                window.url.set('https://example.test/api?scenario=scenariusz_7')
                window.save()
                self.assertEqual(settings.selected_url(), window.url.get())
                window.listbox.selection_clear(0, 'end')
                window.listbox.selection_set(window.names.index('Domyślny'))
                window.choose()
                window.save()
                self.assertEqual(settings.selected_url(), settings.DEFAULT_URL)
                self.assertIn('Zapasowy', settings.load_settings()['servers'])
            finally:
                window.destroy()


class BrokerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eco broker test ')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.broker = None

    def tearDown(self):
        if self.broker:
            self.broker.stop()
        self.temp.cleanup()

    def start_broker(self):
        self.broker = LocalBroker(self.port, data_dir=Path(self.temp.name) / 'persistent data')
        self.broker.start()
        kind, message = self.broker.events.get(timeout=15)
        self.assertEqual(kind, 'ready', message)

    def connect(self, password):
        result = []
        ready = threading.Event()
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        client.tls_set_context(client_context())
        client.username_pw_set('ecowind', password)
        def on_connect(client, userdata, flags, reason, properties):
            result.append(reason.is_failure)
            ready.set()
        client.on_connect = on_connect
        client.connect('127.0.0.1', self.port)
        client.loop_start()
        self.assertTrue(ready.wait(5))
        return client, result[0]

    def test_auth_publish_and_persistence_across_restart(self):
        self.start_broker()
        password = self.broker.password
        rejected, failed = self.connect('incorrect')
        self.assertTrue(failed)
        rejected.disconnect()
        rejected.loop_stop()
        publisher, failed = self.connect(password)
        self.assertFalse(failed)
        info = publisher.publish('ecowind/test', 'próbka', qos=1, retain=True)
        info.wait_for_publish(timeout=5)
        self.assertTrue(info.is_published())
        publisher.disconnect()
        publisher.loop_stop()
        self.broker.stop()
        self.start_broker()
        self.assertEqual(password, self.broker.password)
        subscriber, failed = self.connect(password)
        self.assertFalse(failed)
        received, done = [], threading.Event()
        subscriber.on_message = lambda client, userdata, msg: (received.append(msg.payload.decode()), done.set())
        subscriber.subscribe('ecowind/test', qos=1)
        self.assertTrue(done.wait(5))
        self.assertEqual(received, ['próbka'])
        subscriber.disconnect()
        subscriber.loop_stop()

    def test_broker_requires_tls_and_verified_certificate(self):
        self.start_broker()
        with socket.create_connection(('127.0.0.1', self.port), timeout=3) as raw:
            raw.settimeout(3)
            raw.sendall(b'\x10\x0c\x00\x04MQTT\x04\x02\x00\x05\x00\x00')
            try:
                reply = raw.recv(4)
            except ConnectionResetError:
                reply = b''
            self.assertEqual(reply, b'')
        with socket.create_connection(('127.0.0.1', self.port), timeout=3) as raw:
            with self.assertRaises(ssl.SSLCertVerificationError):
                ssl.create_default_context().wrap_socket(raw, server_hostname='127.0.0.1')
        with socket.create_connection(('127.0.0.1', self.port), timeout=3) as raw:
            with self.assertRaises(ssl.SSLCertVerificationError):
                client_context().wrap_socket(raw, server_hostname='incorrect.invalid')
        with socket.create_connection(('127.0.0.1', self.port), timeout=3) as raw:
            with client_context().wrap_socket(raw, server_hostname='127.0.0.1') as tls:
                self.assertIn(tls.version(), ('TLSv1.2', 'TLSv1.3'))

    def test_occupied_port_is_reported_without_connecting(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', self.port))
            listener.listen()
            self.broker = LocalBroker(self.port, data_dir=Path(self.temp.name))
            self.broker.start()
            kind, message = self.broker.events.get(timeout=5)
            self.assertEqual(kind, 'error')
            self.assertIn('zajęty', message)

    def test_application_starts_and_connects_local_broker(self):
        broker = LocalBroker(self.port, data_dir=Path(self.temp.name))
        with patch('app.fetch_telemetry', side_effect=OSError('offline')), patch('app.load_archived_telemetry', return_value=[]), patch('app.IncidentTelemetryWorker') as workers:
            workers.return_value.errors = Queue()
            workers.return_value.is_alive.return_value = False
            window = EcoWindApp(broker=broker)
            window.withdraw()
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not (window.mqtt.is_connected and window.api_bridge.is_ready):
                    window.update()
                    time.sleep(.02)
                self.assertTrue(window.mqtt.is_connected, window.broker_status.get())
                self.assertTrue(window.api_bridge.is_ready)
                tabs = {window.notebook.tab(tab, 'text'): window.notebook.tab(tab, 'state')
                        for tab in window.notebook.tabs()}
                self.assertEqual(tabs['Połączenie MQTT'], 'hidden')
                self.assertEqual(tabs['Analiza ML'], 'hidden')
                self.assertEqual(window.mqtt_host.get(), '127.0.0.1')
                self.assertTrue(window.mqtt_password.get())
            finally:
                window.close()
            self.assertIsNotNone(broker._process.poll())


class SourceSwitchTests(unittest.TestCase):
    def test_source_change_marks_interrupted_report(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = IncidentTelemetryWorker(IncidentTelemetryManager(directory))
            worker.submit({'data': [{'device_id': 'wt_01_node', 'is_anomaly': True, 'metrics': {}}]})
            worker.stop(reason='ZMIANA_SERWERA')
            deadline = time.monotonic() + 5
            while worker.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(worker.is_alive())
            self.assertTrue(worker.errors.empty())
            report = next(Path(directory).glob('*.jsonl'))
            last = json.loads(report.read_text(encoding='utf-8').splitlines()[-1])
            self.assertEqual(last['typ'], 'PRZERWANIE_OBSERWACJI')
            self.assertEqual(last['powod'], 'ZMIANA_SERWERA')

    def test_old_response_is_discarded_after_server_change(self):
        source = ['https://first.example/api']
        entered, release = threading.Event(), threading.Event()
        def fetch():
            url = source[0]
            if url.endswith('first.example/api'):
                entered.set()
                release.wait(5)
            name = 'old' if 'first' in url else 'new'
            return {'_source_id': settings.source_id(url), 'data': [{'device_id': name, 'metrics': {}}]}
        with patch('app.selected_url', side_effect=lambda: source[0]), patch('app.fetch_telemetry', side_effect=fetch), patch('app.load_archived_telemetry', return_value=[]), patch('app.IncidentTelemetryWorker') as workers:
            workers.return_value.errors = Queue()
            workers.return_value.is_alive.return_value = False
            window = EcoWindApp()
            window.withdraw()
            try:
                self.assertTrue(entered.wait(2))
                source[0] = 'https://second.example/api'
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and window.api_source != source[0]:
                    window.update()
                    time.sleep(.01)
                self.assertEqual(window.api_source, source[0])
                release.set()
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and 'new' not in window.api_records:
                    window.update()
                    time.sleep(.01)
                self.assertIn('new', window.api_records)
                self.assertNotIn('old', window.api_records)
            finally:
                release.set()
                window.close()


if __name__ == '__main__':
    unittest.main()
