"""Uruchom testy projektu po przeniesieniu ich do osobnego katalogu."""
import os
from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parent.parent
tests = root / 'Testy'
application = root / 'Aplikacja'
paths = [str(tests), str(application), str(root)]
sys.path[:0] = [path for path in paths if path not in sys.path]
existing_pythonpath = os.environ.get('PYTHONPATH')
os.environ['PYTHONPATH'] = os.pathsep.join(paths + ([existing_pythonpath] if existing_pythonpath else []))
os.chdir(root)

suite = (unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:]) if len(sys.argv) > 1
         else unittest.defaultTestLoader.discover(str(tests), pattern='test*.py'))
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
