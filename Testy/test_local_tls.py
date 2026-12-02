from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import local_tls


class LocalCertificateTests(unittest.TestCase):
    def test_concurrent_initialization_uses_one_certificate_and_key(self):
        with tempfile.TemporaryDirectory(prefix='eco tls ') as directory, \
             patch.object(local_tls, 'TLS_DIR', Path(directory) / 'cert data'):
            with ThreadPoolExecutor(max_workers=8) as pool:
                pairs = list(pool.map(lambda _: local_tls.ensure_local_certificate(), range(16)))
            self.assertTrue(all(pair == pairs[0] for pair in pairs))
            self.assertTrue(all(path.is_file() for path in pairs[0]))
            local_tls.server_context()
            self.assertTrue(local_tls.client_context().check_hostname)

    def test_incomplete_pair_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory(prefix='eco tls ') as directory, \
             patch.object(local_tls, 'TLS_DIR', Path(directory)):
            local_tls.TLS_DIR.joinpath('localhost.key').write_text('incomplete')
            with self.assertRaisesRegex(RuntimeError, 'Niekompletny'):
                local_tls.ensure_local_certificate()
            self.assertFalse(local_tls.TLS_DIR.joinpath('localhost.crt').exists())

    def test_separate_processes_share_first_certificate(self):
        with tempfile.TemporaryDirectory(prefix='eco tls processes ') as directory:
            env = dict(os.environ, LOCALAPPDATA=directory)
            code = ('import hashlib, local_tls; cert, key = local_tls.ensure_local_certificate(); '
                    'print(hashlib.sha256(cert.read_bytes()).hexdigest())')
            processes = [subprocess.Popen([sys.executable, '-c', code], env=env,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                         for _ in range(4)]
            results = [process.communicate(timeout=20) for process in processes]
            for process, (_, error) in zip(processes, results):
                self.assertEqual(process.returncode, 0, error)
            hashes = [output.strip() for output, _ in results]
            self.assertEqual(len(set(hashes)), 1)
            self.assertEqual(len(hashes[0]), 64)


if __name__ == '__main__':
    unittest.main()
