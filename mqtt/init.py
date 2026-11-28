"""Generate ephemeral lab CA, broker and unique client certificates in the Docker volume."""
import os
from pathlib import Path
import subprocess

ROOT = Path('/lab/pki')
CLIENTS = [f'esp32-turbina-{i:02d}' for i in range(1, 41)] + [
    'scada-centrala', 'scada-backup', 'tinyml-ota-manager', 'dmz-reporter', 'symulator-farmy']

def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def key(path):
    run('openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', str(path))

def issue(name, is_server=False):
    prefix = ROOT / name
    keyfile, csr, cert = [str(prefix) + suffix for suffix in ('.key', '.csr', '.crt')]
    key(keyfile)
    run('openssl', 'req', '-new', '-key', keyfile, '-out', csr, '-subj', f'/CN={name}')
    ext = ROOT / f'{name}.ext'
    ext.write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n'
                   + ('extendedKeyUsage=serverAuth\nsubjectAltName=DNS:broker,DNS:localhost,IP:127.0.0.1\n'
                      if is_server else 'extendedKeyUsage=clientAuth\n'))
    run('openssl', 'x509', '-req', '-in', csr, '-CA', str(ROOT/'ca.crt'),
        '-CAkey', str(ROOT/'ca.key'), '-CAcreateserial', '-out', cert,
        '-days', '30', '-sha256', '-extfile', str(ext))
    os.unlink(csr)
    ext.unlink()

def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (ROOT / '.ready').exists():
        # Remove only partially generated files in the dedicated volume.
        for path in ROOT.iterdir():
            if path.is_file():
                path.unlink()
        key(ROOT/'ca.key')
        run('openssl', 'req', '-new', '-x509', '-key', str(ROOT/'ca.key'),
            '-out', str(ROOT/'ca.crt'), '-days', '30', '-sha256',
            '-subj', '/CN=Eco-Wind-TEST-CA', '-addext', 'basicConstraints=critical,CA:TRUE',
            '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        issue('server', True)
        for client in CLIENTS:
            issue(client)
        (ROOT / '.ready').write_text('test material only\n')
    # Existing lab volumes predate the simulator identity; keep the existing CA.
    if not (ROOT / 'symulator-farmy.crt').is_file() or not (ROOT / 'symulator-farmy.key').is_file():
        issue('symulator-farmy')
    # Tests run inside the broker container. Restrict access to its service account.
    run('chown', '-R', 'mosquitto:mosquitto', str(ROOT))
    for p in ROOT.iterdir():
        p.chmod(0o600 if p.suffix == '.key' else 0o644)
    ROOT.chmod(0o700)
    print(f'Przygotowano lokalne certyfikaty testowe: {len(CLIENTS)} klientów.')

if __name__ == '__main__':
    main()
