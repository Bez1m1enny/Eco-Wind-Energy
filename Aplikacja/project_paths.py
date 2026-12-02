"""Wspólne ścieżki projektu po przeniesieniu kodu do folderu Aplikacja."""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def prepare_imports():
    """Umożliwiaj import pakietu Raporty również przy uruchomieniu pliku z Aplikacja."""
    root = str(PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(1, root)
