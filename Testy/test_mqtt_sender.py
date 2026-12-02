import json
import queue
import socket
import threading
import time
import unittest

from mqtt_sender import MQTTConfig, MQTTTransport


def receive_packet(sock):
    first = sock.recv(1)
    if not first:
        raise EOFError()
    count, factor = 0, 1
    while True:
        b = sock.recv(1)[0]
        count += (b & 127) * factor
        if not b & 128:
            break
        factor *= 128
    data = b''
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise EOFError()
        data += part
    return first[0], data


class TinyBroker:
    """Only the MQTT 5 exchanges needed for the test, not a production broker."""
    def __init__(self, puback_reason):
        self.server = socket.socket()
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(1)
        self.server.settimeout(5)
        self.port = self.server.getsockname()[1]
        self.reason = puback_reason
        self.result = None
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            conn, _ = self.server.accept()
            with conn:
                conn.settimeout(5)
                packet_type, packet = receive_packet(conn)
                assert packet_type == 0x10 and packet[6] == 5
                conn.sendall(b'\x20\x03\x00\x00\x00')
                packet_type, packet = receive_packet(conn)
                assert packet_type & 0xf6 == 0x32  # PUBLISH, QoS 1, not retained
                length = int.from_bytes(packet[:2], 'big')
                topic = packet[2:2 + length].decode()
                mid = packet[2 + length:4 + length]
                assert packet[4 + length] == 0  # no MQTT 5 properties
                data = json.loads(packet[5 + length:].decode())
                self.result = (topic, data)
                conn.sendall(b'\x40\x04' + mid + bytes([self.reason, 0]))
                # Keep the connection open until test-side disconnect.
                try:
                    receive_packet(conn)
                except (EOFError, OSError):
                    pass
        except Exception as exc:
            self.error = exc
        finally:
            self.server.close()


class MQTTTransportTests(unittest.TestCase):
    def wait_for(self, sender, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                event = sender.events.get(timeout=0.1)
            except queue.Empty:
                continue
            if event['type'] == expected:
                return event
        self.fail(f'Missing MQTT event: {expected}')

    def test_published_json_and_pubacks(self):
        for code, event in ((0, 'delivered'), (0x87, 'rejected')):
            with self.subTest(reason_code=code):
                broker = TinyBroker(code)
                sender = MQTTTransport()
                try:
                    self.assertFalse(sender.publish('x', {'wind': 1}))
                    sender.connect(MQTTConfig('127.0.0.1', broker.port, tls=False))
                    self.wait_for(sender, 'connected')
                    self.assertTrue(sender.publish('ecowind/turbina-01/telemetry', {'wind': 7.3}))
                    self.wait_for(sender, event)
                    self.assertEqual(broker.result, ('ecowind/turbina-01/telemetry', {'wind': 7.3}))
                finally:
                    sender.disconnect()
                    broker.thread.join(3)
                if broker.error:
                    raise broker.error

    def test_security_configuration_and_json(self):
        sender = MQTTTransport()
        with self.assertRaises(ValueError):
            sender.connect(MQTTConfig('example.com', cert_file='client.pem'))
        with self.assertRaises(ValueError):
            sender.connect(MQTTConfig('mqtt://host'))
        with self.assertRaises(ValueError):
            sender.connect(MQTTConfig('host', 70000))

    def test_unacknowledged_messages_are_bounded(self):
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(5)
        finish = threading.Event()
        errors = []

        def hold_without_ack():
            try:
                conn, _ = server.accept()
                with conn:
                    receive_packet(conn)
                    conn.sendall(b'\x20\x03\x00\x00\x00')
                    finish.wait(5)
            except Exception as exc:
                errors.append(exc)
            finally:
                server.close()

        thread = threading.Thread(target=hold_without_ack, daemon=True)
        thread.start()
        sender = MQTTTransport()
        try:
            sender.connect(MQTTConfig('127.0.0.1', server.getsockname()[1], tls=False))
            self.wait_for(sender, 'connected')
            accepted = [sender.publish('telemetry', {'wind': 3}) for _ in range(105)]
            self.assertEqual(sum(accepted), 100)
            self.assertFalse(sender.publish('telemetry', '{"wind": NaN}'))
        finally:
            sender.disconnect()
            finish.set()
            thread.join(3)
        if errors:
            raise errors[0]


if __name__ == '__main__':
    unittest.main()
