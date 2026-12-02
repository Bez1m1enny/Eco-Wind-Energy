"""Zarządzany przez aplikację lokalny broker Eclipse Mosquitto."""
import os
import json
from pathlib import Path
from queue import Queue
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from project_paths import PROJECT_ROOT
from local_tls import ensure_local_certificate, client_context


BIN = PROJECT_ROOT / 'vendor' / 'mosquitto'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class LocalBroker:
    def __init__(self, port=1883, binary_dir=BIN, data_dir=None):
        self.port = port
        self.binary_dir = Path(binary_dir)
        self.username = 'ecowind'
        self.password = ''
        self.data_dir = Path(data_dir) if data_dir else Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'EcoWind' / 'broker'
        self.events = Queue()
        self._stop = threading.Event()
        self._process = None
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name='local-mqtt', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)

    def _credentials(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / 'credentials.json'
        try:
            with path.open('x', encoding='utf-8') as stream:
                json.dump({'username': self.username, 'password': secrets.token_urlsafe(32)}, stream)
        except FileExistsError:
            pass
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('username') != self.username or not isinstance(data.get('password'), str) or not data['password']:
            raise RuntimeError('Nieprawidłowy plik danych dostępowych lokalnego brokera.')
        self.password = data['password']

    def _run(self):
        temporary = None
        try:
            temporary = tempfile.TemporaryDirectory(prefix='ecowind-mqtt-')
            directory = Path(temporary.name)
            # Nigdy nie korzystaj z innego procesu zajmującego ten port.
            with socket.socket() as probe:
                if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    probe.bind(('127.0.0.1', self.port))
                except OSError:
                    raise RuntimeError(f'Port 127.0.0.1:{self.port} jest zajęty przez inny proces.') from None
            self._credentials()
            cert_path, key_path = ensure_local_certificate()
            # Hasło jest przekazywane przez stdin, nie przez linię poleceń.
            command = [str(self.binary_dir / 'mosquitto_passwd.exe'), '-c', 'passwords', self.username]
            result = subprocess.run(command, cwd=directory, input=self.password + '\n' + self.password + '\n',
                                    text=True, capture_output=True, timeout=10, creationflags=NO_WINDOW)
            if result.returncode:
                raise RuntimeError('Nie można przygotować uwierzytelniania brokera.')
            (directory / 'acl').write_text('user ecowind\ntopic readwrite ecowind/#\n', encoding='utf-8')
            (directory / 'broker.conf').write_text(
                f'listener {self.port} 127.0.0.1\nallow_anonymous false\n'
                'password_file passwords\nacl_file acl\npersistence true\n'
                f'certfile {cert_path.resolve().as_posix()}\nkeyfile {key_path.resolve().as_posix()}\n'
                'tls_version tlsv1.2\n'
                f'persistence_location {self.data_dir.resolve().as_posix()}/\n'
                'autosave_interval 5\n', encoding='utf-8')
            if self._stop.is_set():
                return
            with (directory / 'broker.log').open('w+', encoding='utf-8') as log:
                self._process = subprocess.Popen([str(self.binary_dir / 'mosquitto.exe'), '-c', 'broker.conf'],
                                                 cwd=directory, stdout=log, stderr=log,
                                                 creationflags=NO_WINDOW)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not self._stop.is_set():
                    if self._process.poll() is not None:
                        log.flush()
                        log.seek(0)
                        detail = log.read()[-1200:].strip()
                        raise RuntimeError('Nie można uruchomić brokera. ' + detail)
                    try:
                        with socket.create_connection(('127.0.0.1', self.port), timeout=.5) as raw_connection, \
                             client_context().wrap_socket(raw_connection, server_hostname='127.0.0.1') as connection:
                            def field(value):
                                value = value.encode('utf-8')
                                return len(value).to_bytes(2, 'big') + value
                            body = (b'\x00\x04MQTT\x04\xc2\x00\x05' + field('ecowind-probe')
                                    + field(self.username) + field(self.password))
                            connection.sendall(b'\x10' + bytes([len(body)]) + body)
                            reply = b''
                            while len(reply) < 4:
                                part = connection.recv(4 - len(reply))
                                if not part:
                                    break
                                reply += part
                            if reply != b'\x20\x02\x00\x00':
                                raise OSError('Broker nie potwierdził uwierzytelnienia.')
                            time.sleep(.15)
                            if self._process.poll() is not None:
                                continue
                            self.events.put(('ready', 'Lokalny broker MQTT działa na 127.0.0.1:' + str(self.port)))
                            break
                    except OSError:
                        self._stop.wait(.1)
                else:
                    if not self._stop.is_set():
                        raise RuntimeError('Broker nie uruchomił się w oczekiwanym czasie.')
                while not self._stop.wait(.25):
                    if self._process.poll() is not None:
                        raise RuntimeError('Lokalny broker MQTT nieoczekiwanie zakończył pracę.')
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            if not self._stop.is_set():
                self.events.put(('error', str(exc)))
        finally:
            if self._process and self._process.poll() is None:
                try:
                    subprocess.run([str(self.binary_dir / 'mosquitto_signal.exe'), '-p', str(self._process.pid), 'shutdown'],
                                   capture_output=True, timeout=2, creationflags=NO_WINDOW)
                except (OSError, subprocess.SubprocessError):
                    self._process.terminate()
                try:
                    self._process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait()
            if temporary is not None:
                temporary.cleanup()
