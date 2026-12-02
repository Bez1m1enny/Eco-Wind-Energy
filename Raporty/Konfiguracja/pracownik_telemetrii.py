"""Asynchroniczna kolejka dla trwałego zapisu telemetrii incydentów."""

from copy import deepcopy
from datetime import datetime, timezone
from queue import Empty, Queue
from threading import Lock, Thread
import time


_STOP = object()


class IncidentTelemetryWorker:
    """Wykonuj operacje dyskowe managera kolejno, poza wątkiem interfejsu.

    ``submit`` rejestruje czas odebrania i przekazuje kopię odpowiedzi.
    ``stop`` wstawia znacznik za wszystkimi przyjętymi odpowiedziami; nie
    oczekuje na zapis. Błędy są dostępne jako teksty w kolejce ``errors``.
    """

    def __init__(self, manager, tick_interval=1.0):
        if tick_interval <= 0:
            raise ValueError('Interwał tick musi być większy od zera.')
        self.manager = manager
        self.tick_interval = tick_interval
        self.errors = Queue()
        self._queue = Queue()
        self._lock = Lock()
        self._stopping = False
        self._stop_reason = None
        self._thread = Thread(target=self._run, name='incident-telemetry', daemon=True)
        self._thread.start()

    def submit(self, payload):
        """Przyjmij odpowiedź, albo zwróć False, jeżeli trwa zamykanie."""
        return self._enqueue('ingest', payload)

    def record_error(self, message):
        """Zarejestruj przerwę pobierania w kolejności względem odpowiedzi."""
        return self._enqueue('note_error', str(message))

    def _enqueue(self, name, value):
        with self._lock:
            if self._stopping:
                return False
            received_monotonic = time.monotonic()
            received_at = datetime.now(timezone.utc)
            self._queue.put_nowait((name, deepcopy(value), received_monotonic, received_at))
            return True

    def stop(self, reason=None):
        """Zaplanuj zakończenie po obsłużeniu kolejki; metoda nie czeka."""
        with self._lock:
            if not self._stopping:
                self._stopping = True
                self._stop_reason = reason
                self._queue.put_nowait(_STOP)

    def is_alive(self):
        return self._thread.is_alive()

    def _call(self, name, *args, **kwargs):
        try:
            errors = getattr(self.manager, name)(*args, **kwargs)
            for error in errors or ():
                self.errors.put(f'{name}: {error}')
        except Exception as exc:
            self.errors.put(f'{name}: {type(exc).__name__}: {exc}')

    def _run(self):
        next_tick = time.monotonic() + self.tick_interval
        try:
            while True:
                timeout = max(0.0, next_tick - time.monotonic())
                try:
                    entry = self._queue.get(timeout=timeout)
                except Empty:
                    # Odczyt czasu i sprawdzenie kolejki pod jedną blokadą
                    # zapobiegają wyprzedzeniu już przyjętych odpowiedzi.
                    with self._lock:
                        tick_at = time.monotonic()
                        observed_at = datetime.now(timezone.utc)
                        try:
                            entry = self._queue.get_nowait()
                        except Empty:
                            entry = None
                    if entry is None:
                        self._call('tick', monotonic_at=tick_at, observed_at=observed_at)
                        next_tick = time.monotonic() + self.tick_interval
                        continue
                if entry is _STOP:
                    break
                name, value, received_monotonic, received_at = entry
                self._call(name, value, received_monotonic=received_monotonic,
                           received_at=received_at)
        finally:
            if self._stop_reason is None:
                self._call('close')
            else:
                self._call('close', reason=self._stop_reason)
