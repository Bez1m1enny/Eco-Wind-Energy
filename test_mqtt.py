"""Real MQTT 5/TLS client tests; run inside broker container as mosquitto user."""
import socket
import ssl
import struct
import time
import uuid

ROOT = '/lab/pki/'

def varint(n):
    out = bytearray()
    while True:
        v = n % 128
        n //= 128
        out.append(v | (128 if n else 0))
        if not n:
            return bytes(out)

def utf(s):
    b = s.encode()
    return struct.pack('!H', len(b)) + b

def packet(kind, data):
    return bytes([kind]) + varint(len(data)) + data

class Client:
    def __init__(self, identity=None):
        context = ssl.create_default_context(cafile=ROOT+'ca.crt')
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        if identity:
            context.load_cert_chain(ROOT+identity+'.crt', ROOT+identity+'.key')
        self.sock = context.wrap_socket(socket.create_connection(('127.0.0.1', 8883), timeout=3), server_hostname='localhost')
        if self.sock.version() != 'TLSv1.3':
            raise RuntimeError(f'Nieoczekiwana wersja TLS: {self.sock.version()}')
        self.sock.settimeout(3)
        cid = 'test-' + uuid.uuid4().hex[:16]
        self.send(0x10, utf('MQTT') + b'\x05\x02\x00\x1e\x00' + utf(cid))
        kind, body = self.recv()
        if kind >> 4 != 2 or len(body) < 2 or body[1] != 0:
            raise RuntimeError(f'CONNECT nie powiódł się: {kind:x}, {body.hex()}')

    def send(self, kind, data):
        self.sock.sendall(packet(kind, data))

    def readn(self, n):
        out = b''
        while len(out) < n:
            chunk = self.sock.recv(n-len(out))
            if not chunk:
                raise ConnectionError('broker zamknął połączenie')
            out += chunk
        return out

    def recv(self):
        kind = self.readn(1)[0]
        remaining, multiplier = 0, 1
        for _ in range(4):
            b = self.readn(1)[0]
            remaining += (b & 127) * multiplier
            multiplier *= 128
            if not b & 128:
                return kind, self.readn(remaining)
        raise ValueError('Nieprawidłowy Remaining Length')

    def subscribe(self, topic):
        self.send(0x82, b'\x00\x01\x00' + utf(topic) + b'\x00')
        kind, body = self.recv()
        if kind >> 4 != 9 or body[:2] != b'\x00\x01' or body[-1] >= 0x80:
            raise RuntimeError(f'SUBACK: {kind:x} {body.hex()}')

    def publish(self, topic, payload):
        self.send(0x32, utf(topic) + b'\x00\x02\x00' + payload)
        kind, body = self.recv()
        if kind >> 4 != 4 or body[:2] != b'\x00\x02':
            raise RuntimeError(f'PUBACK: {kind:x} {body.hex()}')
        return body[2] if len(body) > 2 else 0

    def receive_payload(self):
        kind, body = self.recv()
        if kind >> 4 != 3:
            raise RuntimeError(f'Oczekiwano PUBLISH: {kind:x}')
        topic_len = int.from_bytes(body[:2], 'big')
        pos = 2 + topic_len
        if (kind >> 1) & 3:
            pos += 2
        # These tests request QoS 0 and broker emits empty properties.
        if body[pos] != 0:
            raise RuntimeError('Nieoczekiwane właściwości PUBLISH')
        return body[pos+1:]

    def close(self):
        self.sock.close()

def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print('OK:', message, flush=True)

def main():
    last = None
    for _ in range(30):
        try:
            probe = Client('scada-centrala')
            probe.close()
            break
        except (OSError, ssl.SSLError, RuntimeError) as error:
            last = error
            time.sleep(1)
    else:
        raise RuntimeError(f'Broker nie wystartował: {last}')
    try:
        bad = Client()
        bad.close()
    except (OSError, ssl.SSLError, RuntimeError):
        print('OK: połączenie bez certyfikatu klienta odrzucone', flush=True)
    else:
        raise AssertionError('Klient bez certyfikatu został wpuszczony')

    scada = Client('scada-centrala')
    turbine = Client('esp32-turbina-01')
    other = Client('esp32-turbina-02')
    ota = Client('tinyml-ota-manager')
    try:
        topic1 = 'ecowind/zone-a/turbina-01/status'
        topic2 = 'ecowind/zone-a/turbina-02/status'
        scada.subscribe(topic1)
        value = b'test-' + uuid.uuid4().hex.encode()
        check(turbine.publish(topic1, value) < 0x80, 'turbina 01 publikuje własny status')
        check(scada.receive_payload() == value, 'SCADA odbiera status turbiny 01')
        result = turbine.publish(topic2, b'nieuprawniona-proba')
        check(result == 0x87, f'turbina 01 nie publikuje statusu turbiny 02 (PUBACK 0x{result:02x})')

        # Mosquitto may accept SUBSCRIBE and enforce read ACL at delivery.
        turbine.subscribe(topic2)
        check(other.publish(topic2, b'czy-turbina-01-odczyta') < 0x80, 'turbina 02 publikuje własny status')
        turbine.sock.settimeout(1.5)
        try:
            turbine.receive_payload()
        except socket.timeout:
            print('OK: ACL uniemożliwia odczyt statusu innej turbiny', flush=True)
        else:
            raise AssertionError('ACL nie zablokowała odczytu statusu innej turbiny')
        turbine.sock.settimeout(3)
        ota_topic = 'ecowind/zone-a/turbina-01/ota/model'
        turbine.subscribe(ota_topic)
        check(ota.publish(ota_topic, b'model-testowy') < 0x80, 'OTA publikuje do turbiny 01')
        check(turbine.receive_payload() == b'model-testowy', 'turbina 01 odbiera własne OTA')
    finally:
        for client in (scada, turbine, other, ota):
            client.close()
    print('Wszystkie testy MQTT/mTLS zakończone powodzeniem.', flush=True)

if __name__ == '__main__':
    main()
