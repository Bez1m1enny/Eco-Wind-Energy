"""Usuwanie wyłącznie plików raportów z dwóch katalogów projektu."""
import os
from pathlib import Path
import stat

from project_paths import PROJECT_ROOT

REPORTS_DIR = PROJECT_ROOT / 'Raporty'


def _is_link_or_reparse(info):
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)))


def delete_reports(*, reports_dir=None, category='all'):
    """Usuń raporty JSONL, pozostawiając katalogi i pliki konfiguracji.

    Nie przechodź przez dowiązania ani punkty ponownej analizy Windows. Wynik
    zawiera liczbę usuniętych plików i błędy; częściowe usunięcie jest jawne.
    """
    folders = {
        'all': ('Historia pomiarów', 'Incydenty'),
        'history': ('Historia pomiarów',),
        'incidents': ('Incydenty',),
    }
    if category not in folders:
        raise ValueError(f'Nieznany rodzaj raportów: {category}')
    root = Path(reports_dir) if reports_dir is not None else REPORTS_DIR
    deleted, errors = 0, []

    def scan(directory):
        nonlocal deleted
        try:
            info = directory.lstat()
            if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
                errors.append(f'{directory}: pominięto dowiązanie lub nieprawidłowy katalog')
                return
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        entry_info = entry.stat(follow_symlinks=False)
                        if _is_link_or_reparse(entry_info):
                            errors.append(f'{path}: pominięto dowiązanie lub punkt ponownej analizy')
                        elif stat.S_ISDIR(entry_info.st_mode):
                            scan(path)
                        elif stat.S_ISREG(entry_info.st_mode) and path.suffix.lower() == '.jsonl':
                            path.unlink()
                            deleted += 1
                    except FileNotFoundError:
                        # Plik mógł zostać usunięty równocześnie przez inny proces.
                        continue
                    except OSError as exc:
                        errors.append(f'{path}: {exc}')
        except FileNotFoundError:
            return
        except OSError as exc:
            errors.append(f'{directory}: {exc}')

    try:
        if _is_link_or_reparse(root.lstat()):
            return 0, [f'{root}: katalog raportów jest dowiązaniem lub punktem ponownej analizy']
    except FileNotFoundError:
        return 0, []
    except OSError as exc:
        return 0, [f'{root}: {exc}']
    for folder in folders[category]:
        scan(root / folder)
    return deleted, errors
