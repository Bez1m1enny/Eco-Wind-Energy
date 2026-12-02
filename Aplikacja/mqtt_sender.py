"""Non-blocking MQTT transport for synthetic telemetry (Paho MQTT 2.1)."""
from dataclasses import dataclass, field
import json
import queue
import ssl
import sys
import threading
from pathlib import Path
from project_paths import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / 'vendor'))
import paho.mqtt.client as mqtt


@dataclass
class MQTTConfig:
    host: str
    port: int = 8883
    tls: bool = True
    ca_file: str = ''
    cert_file: str = ''
    key_file: str = ''
    username: str = ''
    password: str = field(default='', repr=False)


class MQTTTransport:
    """The only network thread is Paho's; GUI accesses events via a queue.

    Publish returns whether Paho accepted a message for delivery, not whether
    the broker confirmed it. At most 100 QoS 1 messages may be outstanding.
    """
    def __init__(self):
        self.events = queue.Queue(maxsize=100)
        self._lock = threading.Lock()
        self._client = None
        self._connected = False

    @property
    def is_connected(self):
        with self._lock:
            return self._connected

    def _event(self, event_type, message):
        event = {'type': event_type, 'message': message}
        try:
            self.events.put_nowait(event)
        except queue.Full:
            # Frequent success notifications must not evict a rejection or
            # connection error while the GUI is busy; counters are approximate
            # if the UI cannot keep up with PUBACK traffic.
            if event_type == 'delivered':
                return
            try:
                self.events.get_nowait()
            except queue.Empty:
                pass
            try:
                self.events.put_nowait(event)
            except queue.Full:
                pass

    def connect(self, config):
        host = config.host.strip()
        if not host or '://' in host or any(c.isspace() for c in host):
            raise ValueError('Podaj nazwę hosta lub adres IP brokera bez protokołu.')
        try:
            port = int(config.port)
        except (TypeError, ValueError):
            raise ValueError('Port musi być liczbą od 1 do 65535.') from None
        if not 1 <= port <= 65535:
            raise ValueError('Port musi być liczbą od 1 do 65535.')
        cert_file, key_file = config.cert_file.strip(), config.key_file.strip()
        if bool(cert_file) != bool(key_file):
            raise ValueError('Do mTLS podaj zarówno certyfikat klienta, jak i klucz prywatny.')
        if not config.tls and (cert_file or key_file or config.ca_file.strip()):
            raise ValueError('Certyfikaty wymagają włączenia TLS.')

        with self._lock:
            if self._client is not None:
                raise ValueError('Najpierw rozłącz bieżące połączenie MQTT.')
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        client.max_queued_messages_set(100)
        client.max_inflight_messages_set(20)
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        if config.username:
            client.username_pw_set(config.username, config.password or None)
        if config.tls:
            context = ssl.create_default_context(cafile=config.ca_file.strip() or None)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            if cert_file:
                context.load_cert_chain(cert_file, key_file)
            client.tls_set_context(context)
        client.on_connect = self._on_connect
        client.on_connect_fail = self._on_connect_fail
        client.on_disconnect = self._on_disconnect
        client.on_publish = self._on_publish
        with self._lock:
            self._client = client
            self._connected = False
        try:
            client.connect_async(host, port, keepalive=60)
            self._event('connecting', 'Łączenie z brokerem MQTT w tle.')
            client.loop_start()
        except Exception:
            with self._lock:
                if self._client is client:
                    self._client = None
            raise

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        with self._lock:
            if self._client is not client:
                return
            self._connected = not reason_code.is_failure
        if reason_code.is_failure:
            self._event('error', f'Broker odrzucił połączenie: {reason_code}.')
        else:
            self._event('connected', 'Połączono z brokerem MQTT.')

    def _on_connect_fail(self, client, userdata):
        with self._lock:
            if self._client is not client:
                return
            self._connected = False
        self._event('error', 'Połączenie nie powiodło się; ponawianie w tle. Sprawdź adres, port i TLS.')

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self._lock:
            if self._client is not client:
                return
            self._connected = False
        self._event('disconnected', 'Utracono połączenie MQTT; ponawianie w tle. Nowe odczyty nie są kolejkowane.')

    def _on_publish(self, client, userdata, mid, reason_code, properties):
        with self._lock:
            if self._client is not client:
                return
        if reason_code.is_failure:
            self._event('rejected', f'Broker odrzucił wiadomość MQTT (PUBACK {reason_code}).')
        else:
            self._event('delivered', 'Broker potwierdził wiadomość MQTT (PUBACK).')

    def publish(self, topic, payload):
        with self._lock:
            client = self._client if self._connected else None
        if client is None:
            return False
        try:
            if isinstance(payload, str):
                # Reject invalid JSON rather than accidentally sending arbitrary text.
                json.loads(payload, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                data = payload
            else:
                data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            info = client.publish(topic, data, qos=1, retain=False)
            return info.rc == mqtt.MQTT_ERR_SUCCESS
        except (TypeError, ValueError, UnicodeError):
            self._event('error', 'Nie udało się utworzyć poprawnej wiadomości JSON lub tematu MQTT.')
            return False

    def disconnect(self):
        with self._lock:
            client, self._client = self._client, None
            self._connected = False
        if client is None:
            return
        self._event('disconnected', 'Rozłączono MQTT; oczekujące wiadomości nie są przechowywane.')
        def close():
            try:
                client.disconnect()
            finally:
                client.loop_stop()
        threading.Thread(target=close, name='mqtt-close', daemon=True).start()
