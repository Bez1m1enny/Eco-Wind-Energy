"""Uruchamiaj lokalny symulator w tle, gdy jest źródłem SCADA."""
from queue import Queue
import threading

from local_identity import is_local_simulator
from lokalny_model import DEFAULT, LocalTelemetryModel, save_config
from symulator_lokalny import LocalHTTPServer


class LocalSimulatorManager:
    def __init__(self, port=8765, *, model_factory=LocalTelemetryModel):
        self.port = port
        self.model_factory = model_factory
        self.events = Queue()
        self._condition = threading.Condition()
        self._enabled = False
        self._closed = False
        self._thread = None
        self._server = None
        self._server_thread = None
        self._state = None
        self._session_started = False

    def start(self):
        with self._condition:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, name='local-simulator-manager', daemon=True)
            self._thread.start()

    def set_enabled(self, enabled):
        with self._condition:
            self._enabled = bool(enabled)
            self._condition.notify_all()

    def stop(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        if self._thread:
            self._thread.join(timeout=5)

    def _emit(self, kind, message):
        state = (kind, message)
        if state != self._state:
            self._state = state
            self.events.put(state)

    def _stop_owned(self):
        server, self._server = self._server, None
        worker, self._server_thread = self._server_thread, None
        if server:
            if worker and worker.is_alive():
                server.shutdown()
            server.server_close()
            if worker:
                worker.join(timeout=2)

    def _run(self):
        try:
            while True:
                with self._condition:
                    if self._closed:
                        break
                    enabled = self._enabled
                if not enabled:
                    self._stop_owned()
                    self._state = None
                    with self._condition:
                        if not self._closed and not self._enabled:
                            self._condition.wait()
                    continue
                if self._server:
                    if self._server_thread.is_alive():
                        delay = .5
                    else:
                        self._stop_owned()
                        self._emit('error', 'Lokalny symulator zatrzymał się; ponawianie uruchomienia.')
                        delay = 1
                elif is_local_simulator(self.port):
                    # Już działająca sesja może mieć celowo wybrany scenariusz.
                    self._session_started = True
                    self._emit('ready', 'Lokalny symulator działa w innym oknie.')
                    delay = 1
                else:
                    server = None
                    try:
                        model = self.model_factory()
                        server = LocalHTTPServer(('127.0.0.1', self.port), model)
                        with self._condition:
                            if self._closed or not self._enabled:
                                server.server_close()
                                continue
                            if not self._session_started:
                                save_config('normal', DEFAULT['device_id'])
                        worker = threading.Thread(target=server.serve_forever,
                                                  kwargs={'poll_interval': .1}, daemon=True)
                        self._server, self._server_thread = server, worker
                        worker.start()
                        self._session_started = True
                        self._emit('ready', 'Lokalny symulator działa automatycznie w SCADA.')
                        delay = .5
                    except (OSError, ValueError, RuntimeError) as exc:
                        if self._server is server and self._server is not None:
                            self._stop_owned()
                        elif server is not None:
                            server.server_close()
                        self._emit('error', f'Nie można uruchomić symulatora (port {self.port}): {exc}')
                        delay = 2
                with self._condition:
                    if not self._closed and self._enabled:
                        self._condition.wait(delay)
        finally:
            self._stop_owned()
