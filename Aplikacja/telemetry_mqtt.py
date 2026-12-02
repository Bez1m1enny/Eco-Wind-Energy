"""Przekazuj kompletne odpowiedzi API przez lokalny broker MQTT."""
import json
import threading
import time
import uuid

from mqtt_sender import mqtt
from local_tls import client_context


API_TOPIC = 'ecowind/api/scenariusz_7/telemetry'


class TelemetryBridge:
    """Publikuj i odbieraj tę samą odpowiedź, zanim trafi ona do widoku.

    Oddzielne połączenie nie zależy od ręcznych ustawień symulatora MQTT.
    Odpowiedzi są identyfikowane losowym identyfikatorem sesji i żądania;
    zaległe, zachowane lub obce komunikaty nie są traktowane jako nowe dane.
    """
    def __init__(self):
        self.session = uuid.uuid4().hex
        self._condition = threading.Condition()
        self._client = None
        self._ready = False
        self._closed = False
        self._error = None
        self._pending = {}

    @property
    def is_ready(self):
        with self._condition:
            return self._ready and not self._closed

    def start(self, host, port, username, password):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
        client.tls_set_context(client_context())
        client.username_pw_set(username, password)
        client.reconnect_delay_set(min_delay=1, max_delay=10)
        client.max_queued_messages_set(2)
        client.on_connect = self._on_connect
        client.on_subscribe = self._on_subscribe
        client.on_message = self._on_message
        client.on_disconnect = self._on_disconnect
        client.on_connect_fail = self._on_connect_fail
        with self._condition:
            if self._closed:
                return
            self._client = client
        try:
            client.connect_async(host, port, keepalive=60)
            client.loop_start()
        except Exception as exc:
            self.fail(f'Nie można połączyć telemetrii z MQTT: {exc}')

    def fail(self, message):
        with self._condition:
            self._ready = False
            self._error = message
            self._condition.notify_all()

    def _on_connect(self, client, userdata, flags, reason, properties):
        if reason.is_failure:
            self.fail(f'Broker odrzucił telemetrię API: {reason}.')
            return
        with self._condition:
            self._ready = False
            self._error = None
        result, _ = client.subscribe(API_TOPIC, qos=1)
        if result != mqtt.MQTT_ERR_SUCCESS:
            self.fail('Nie udało się zasubskrybować telemetrii API w MQTT.')

    def _on_subscribe(self, client, userdata, mid, reasons, properties):
        with self._condition:
            if not reasons or any(reason.is_failure for reason in reasons):
                self._error = 'Broker odrzucił subskrypcję telemetrii API.'
                self._ready = False
            else:
                self._error = None
                self._ready = True
            self._condition.notify_all()

    def _on_message(self, client, userdata, message):
        if message.topic != API_TOPIC or message.retain or len(message.payload) > 10_000_000:
            return
        try:
            envelope = json.loads(message.payload.decode('utf-8'))
            if not isinstance(envelope, dict) or envelope.get('session') != self.session:
                return
            request_id = envelope.get('request_id')
            if not isinstance(request_id, str):
                return
        except (UnicodeError, ValueError):
            return
        with self._condition:
            pending = self._pending.get(request_id)
            if pending is not None and message.payload == pending['wire']:
                pending['received'] = envelope['payload']
                self._condition.notify_all()

    def _on_disconnect(self, client, userdata, flags, reason, properties):
        self.fail('Utracono połączenie telemetrii z brokerem MQTT.')

    def _on_connect_fail(self, client, userdata):
        self.fail('Nie można połączyć telemetrii z brokerem MQTT.')

    def transfer(self, payload, timeout=8):
        """Zwróć dane odebrane przez subskrypcję; nie używaj obejścia brokera."""
        deadline = time.monotonic() + timeout
        request_id = uuid.uuid4().hex
        envelope = {'version': 1, 'session': self.session, 'request_id': request_id, 'payload': payload}
        wire = json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(wire) > 10_000_000:
            raise ValueError('Odpowiedź API jest za duża do przekazania przez MQTT (limit 10 MB).')
        with self._condition:
            while not self._ready:
                if self._closed:
                    raise RuntimeError('Połączenie telemetrii z MQTT zostało zamknięte.')
                if self._error:
                    raise RuntimeError(self._error)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Oczekiwanie na połączenie telemetrii z brokerem MQTT.')
                self._condition.wait(remaining)
            pending = {'wire': wire, 'received': None}
            self._pending[request_id] = pending
            try:
                info = self._client.publish(API_TOPIC, wire, qos=1, retain=False)
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise RuntimeError('Nie udało się wysłać telemetrii API do brokera MQTT.')
                while pending['received'] is None:
                    if self._closed or not self._ready:
                        raise RuntimeError(self._error or 'Połączenie z brokerem MQTT zostało przerwane.')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Broker nie dostarczył telemetrii API w wymaganym czasie.')
                    self._condition.wait(remaining)
                return pending['received']
            finally:
                self._pending.pop(request_id, None)

    def stop(self):
        with self._condition:
            self._closed = True
            self._ready = False
            client = self._client
            self._condition.notify_all()
        if client:
            client.disconnect()
            client.loop_stop()
