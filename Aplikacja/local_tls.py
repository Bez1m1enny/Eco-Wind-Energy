"""Lokalny certyfikat serwerowy dla HTTPS i brokera MQTT."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import ipaddress
import os
from pathlib import Path
import ssl
import tempfile
import time

TLS_DIR = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'EcoWind' / 'tls'


@contextmanager
def _lock_file(path):
    # Ten sam certyfikat muszą zobaczyć proces SCADA, administrator i symulator.
    with path.open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            deadline = time.monotonic() + 15
            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Nie można zablokować pliku certyfikatu TLS.')
                    time.sleep(.05)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def ensure_local_certificate():
    """Utwórz jeden unikatowy certyfikat tylko dla lokalnej instalacji."""
    TLS_DIR.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = TLS_DIR / 'localhost.crt', TLS_DIR / 'localhost.key'
    with _lock_file(TLS_DIR / 'certificate.lock'):
        if cert_path.exists() and key_path.exists():
            return cert_path, key_path
        if cert_path.exists() or key_path.exists():
            raise RuntimeError('Niekompletny lokalny certyfikat TLS; sprawdź folder ' + str(TLS_DIR))
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
        except ImportError as exc:
            raise RuntimeError('Do utworzenia lokalnego certyfikatu TLS potrzebny jest pakiet cryptography. Zainstaluj go poleceniem python -m pip install cryptography.') from exc
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Eco-Wind localhost')])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1')),
                                                            x509.DNSName('localhost')]), critical=False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .sign(key, hashes.SHA256()))
        key_bytes = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())
        cert_bytes = cert.public_bytes(serialization.Encoding.PEM)
        try:
            # Klucz zapisujemy jako pierwszy; niekompletna para nigdy nie jest używana.
            with key_path.open('xb') as stream:
                stream.write(key_bytes)
            if os.name != 'nt':
                key_path.chmod(0o600)
            with cert_path.open('xb') as stream:
                stream.write(cert_bytes)
        except OSError:
            key_path.unlink(missing_ok=True)
            cert_path.unlink(missing_ok=True)
            raise
    return cert_path, key_path


def client_context():
    cert, _ = ensure_local_certificate()
    context = ssl.create_default_context(cafile=str(cert))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def server_context():
    cert, key = ensure_local_certificate()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    return context
