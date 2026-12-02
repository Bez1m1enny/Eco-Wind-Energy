import json
from pathlib import Path
from queue import Queue
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from app import EcoWindApp
from local_broker import LocalBroker
from local_tls import client_context
from mqtt_sender import mqtt
from telemetry_mqtt import API_TOPIC, TelemetryBridge
from telemetry_settings import source_id
from historia_pomiarow import MeasurementHistoryManager
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from test_api_schedule import FakeWindow


class TelemetryMQTTTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='eco-mqtt-api-')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.broker = LocalBroker(self.port, data_dir=Path(self.temporary.name))
        self.bridge = None
        self.observer = None

    def tearDown(self):
        if self.observer:
            self.observer.disconnect()
            self.observer.loop_stop()
        if self.bridge:
            self.bridge.stop()
        self.broker.stop()
        self.temporary.cleanup()

    def start_broker(self):
        self.broker.start()
        kind, message = self.broker.events.get(timeout=15)
        self.assertEqual(kind, 'ready', message)

    def subscribe(self):
        connected, subscribed = threading.Event(), threading.Event()
        received = Queue()
        observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        observer.tls_set_context(client_context())
        observer.username_pw_set(self.broker.username, self.broker.password)
        observer.on_connect = lambda client, userdata, flags, reason, properties: connected.set() if not reason.is_failure else None
        observer.on_subscribe = lambda client, userdata, mid, reasons, properties: subscribed.set()
        observer.on_message = lambda client, userdata, message: received.put((message.topic, json.loads(message.payload), message.retain))
        observer.connect('127.0.0.1', self.port)
        observer.loop_start()
        self.observer = observer
        self.assertTrue(connected.wait(5))
        observer.subscribe(API_TOPIC, qos=1)
        self.assertTrue(subscribed.wait(5))
        return received

    def test_api_snapshot_is_sent_through_real_broker(self):
        self.start_broker()
        received = self.subscribe()
        self.bridge = TelemetryBridge()
        self.bridge.start('127.0.0.1', self.port, self.broker.username, self.broker.password)
        snapshot = {'status': 'ok', 'scenario_id': 'scenariusz_7', 'data': [
            {'device_id': 'wt_01_node', 'metrics': {'wind_speed_m_s': 12.5}}]}
        delivered = self.bridge.transfer(snapshot)
        topic, envelope, retained = received.get(timeout=5)
        self.assertEqual(topic, API_TOPIC)
        self.assertEqual(envelope['payload'], snapshot)
        self.assertEqual(delivered, snapshot)
        self.assertFalse(retained)
        self.assertEqual(envelope['version'], 1)

    def test_application_displays_only_brokered_data_and_marks_disconnect(self):
        url = 'https://test.example/api'
        snapshot = {'status': 'ok', 'scenario_id': 'scenariusz_7', '_source_id': source_id(url), 'data': [
            {'device_id': 'wt_01_node', 'is_anomaly': False, 'metrics': {'wind_speed_m_s': 12.5}}]}
        archive = [{'device_id': 'wt_04_node', 'metrics': {'wind_speed_m_s': 99}}]
        with patch('app.selected_url', return_value=url), patch('app.fetch_telemetry', return_value=snapshot), patch('app.load_archived_telemetry', return_value=archive), patch('app.IncidentTelemetryWorker') as workers:
            workers.return_value.errors = Queue()
            workers.return_value.is_alive.return_value = False
            window = EcoWindApp(broker=self.broker)
            window.withdraw()
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and 'wt_01_node' not in window.api_current_ids:
                    window.update()
                    time.sleep(.02)
                self.assertEqual(window.api_current_ids, {'wt_01_node'}, window.api_status.get())
                self.assertEqual(window.api_records['wt_01_node']['metrics']['wind_speed_m_s'], 12.5)
                self.assertNotIn('wt_04_node', window.api_current_ids)
                received = self.subscribe()
                window.api_request()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and received.empty():
                    window.update()
                    time.sleep(.02)
                topic, envelope, _ = received.get_nowait()
                self.assertEqual(topic, API_TOPIC)
                self.assertEqual(envelope['payload']['data'], snapshot['data'])
                self.broker.stop()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and window.api_current_ids:
                    window.update()
                    time.sleep(.02)
                self.assertFalse(window.api_current_ids)
                self.assertIn('archiwalne', window.api_status.get())
                self.assertFalse(window.api_charts.current)
            finally:
                window.close()


    def test_failure_does_not_return_direct_api_data(self):
        self.bridge = TelemetryBridge()
        self.bridge.fail('Broker niedostępny')
        with self.assertRaisesRegex(RuntimeError, 'Broker niedostępny'):
            self.bridge.transfer({'data': []}, timeout=.1)

    def test_old_server_response_is_not_published_after_switch(self):
        source = ['https://first.example/api']
        entered, release = threading.Event(), threading.Event()
        def fetch():
            url = source[0]
            if url == 'https://first.example/api':
                entered.set()
                release.wait(5)
            return {'_source_id': source_id(url), 'data': [
                {'device_id': 'old' if 'first' in url else 'new', 'metrics': {}}]}
        with patch('app.selected_url', side_effect=lambda: source[0]), patch('app.fetch_telemetry', side_effect=fetch), patch('app.load_archived_telemetry', return_value=[]), patch('app.IncidentTelemetryWorker') as workers:
            workers.return_value.errors = Queue()
            workers.return_value.is_alive.return_value = False
            window = EcoWindApp(broker=self.broker)
            window.withdraw()
            try:
                self.assertTrue(entered.wait(2))
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not window.api_bridge.is_ready:
                    window.update()
                    time.sleep(.02)
                self.assertTrue(window.api_bridge.is_ready)
                received = self.subscribe()
                source[0] = 'https://second.example/api'
                release.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and received.empty():
                    window.update()
                    time.sleep(.02)
                _, envelope, _ = received.get_nowait()
                self.assertEqual(envelope['payload']['_source_id'], source_id(source[0]))
                self.assertEqual(envelope['payload']['data'][0]['device_id'], 'new')
            finally:
                release.set()
                window.close()

    def test_api_data_received_from_broker_is_written_to_history(self):
        url = 'https://test.example/api'
        snapshot = {'status': 'ok', 'scenario_id': 'scenariusz_7', '_source_id': source_id(url), 'data': [
            {'device_id': 'wt_01_node', 'is_anomaly': False, 'timestamp': '2026-12-01T10:00:00Z',
             'metrics': {'wind_speed_m_s': 10.25}}]}
        history = Path(self.temporary.name) / 'history'
        incident_dir = Path(self.temporary.name) / 'incidents'
        with patch('app.selected_url', return_value=url), patch('app.fetch_telemetry', return_value=snapshot), \
             patch('app.load_archived_telemetry', return_value=[]), patch('app.zapisz_zdarzenie'), \
             patch('app.MeasurementHistoryManager', side_effect=lambda: MeasurementHistoryManager(history)), \
             patch('app.IncidentTelemetryManager', side_effect=lambda: IncidentTelemetryManager(incident_dir)):
            window = EcoWindApp(broker=self.broker)
            window.withdraw()
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and 'wt_01_node' not in window.api_current_ids:
                    window.update()
                    time.sleep(.02)
                self.assertIn('wt_01_node', window.api_current_ids, window.api_status.get())
                window.close()
                deadline = time.monotonic() + 5
                while window.telemetry_worker.is_alive() and time.monotonic() < deadline:
                    window.update()
                    time.sleep(.01)
                self.assertFalse(window.telemetry_worker.is_alive())
                path = next(history.rglob('*.jsonl'))
                data = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                self.assertEqual(data[0]['pomiar'], snapshot['data'][0])
                self.assertEqual(data[0]['zrodlo_id'], source_id(url))
            finally:
                if not window.closing:
                    window.close()


class BrokerQueueTests(unittest.TestCase):
    def test_disconnect_before_gui_processes_response_does_not_mark_it_current(self):
        window = FakeWindow()
        window.api_bridge = Mock(is_ready=False)
        window.api_results.put(({'data': [{'device_id': 'wt_01_node', 'metrics': {}}]}, None))
        window.poll_api()
        self.assertFalse(window.api_current_ids)
        window.telemetry_worker.submit.assert_not_called()
        self.assertIn('MQTT', window.api_status.set.call_args.args[0])



if __name__ == '__main__':
    unittest.main()
