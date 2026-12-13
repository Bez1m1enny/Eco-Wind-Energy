"""Bezpieczne wyliczanie i odczyt raportów historii pomiarów JSONL."""
from datetime import datetime
import json
import os
from pathlib import Path
import stat

from historia_pomiarow import HISTORY_DIR


def _is_link_or_reparse(info):
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, 'st_file_attributes', 0) &
                 getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)))


def _has_detected_anomaly(path):
    with path.open('r', encoding='utf-8') as stream:
        for line in stream:
            try:
                report_row = json.loads(line)
            except json.JSONDecodeError:
                continue
            measurement = report_row.get('pomiar') if isinstance(report_row, dict) else None
            if isinstance(measurement, dict) and measurement.get('is_anomaly') is True:
                return True
    return False


def list_reports(directory=None):
    """Zwróć raporty uporządkowane od najnowszego oraz błędy skanowania."""
    root = Path(directory) if directory is not None else HISTORY_DIR
    reports, errors = [], []
    try:
        root_info = root.lstat()
    except FileNotFoundError:
        return reports, errors
    except OSError as exc:
        return reports, [f'{root}: {exc}']
    if _is_link_or_reparse(root_info) or not stat.S_ISDIR(root_info.st_mode):
        return reports, [f'{root}: pominięto dowiązanie lub nieprawidłowy katalog']

    try:
        with os.scandir(root) as device_entries:
            for device_entry in device_entries:
                try:
                    device_info = device_entry.stat(follow_symlinks=False)
                    if _is_link_or_reparse(device_info):
                        errors.append(f'{device_entry.path}: pominięto dowiązanie lub punkt ponownej analizy')
                        continue
                    if not stat.S_ISDIR(device_info.st_mode):
                        continue
                    with os.scandir(device_entry.path) as report_entries:
                        for report_entry in report_entries:
                            try:
                                info = report_entry.stat(follow_symlinks=False)
                                if _is_link_or_reparse(info):
                                    errors.append(f'{report_entry.path}: pominięto dowiązanie lub punkt ponownej analizy')
                                elif (stat.S_ISREG(info.st_mode) and
                                      Path(report_entry.name).suffix.lower() == '.jsonl'):
                                    report_path = Path(report_entry.path)
                                    try:
                                        has_anomaly = _has_detected_anomaly(report_path)
                                    except (OSError, UnicodeError) as exc:
                                        errors.append(f'{report_path}: nie można sprawdzić anomalii: {exc}')
                                        has_anomaly = False
                                    reports.append({
                                        'path': report_path,
                                        'name': report_entry.name,
                                        'device': device_entry.name,
                                        'modified_at': datetime.fromtimestamp(info.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
                                        'modified_timestamp': info.st_mtime,
                                        'has_anomaly': has_anomaly,
                                    })
                            except FileNotFoundError:
                                continue
                            except OSError as exc:
                                errors.append(f'{report_entry.path}: {exc}')
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    errors.append(f'{device_entry.path}: {exc}')
    except OSError as exc:
        errors.append(f'{root}: {exc}')

    reports.sort(key=lambda report: (report['modified_timestamp'], report['name']), reverse=True)
    return reports, errors


def load_report(path, directory=None):
    """Wczytaj poprawne wiersze raportu; błędne linie zwróć jako jawne błędy."""
    root = (Path(directory) if directory is not None else HISTORY_DIR).absolute()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.absolute()
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        raise ValueError('Raport znajduje się poza katalogiem historii pomiarów.') from None
    if len(relative.parts) != 2 or candidate.suffix.lower() != '.jsonl':
        raise ValueError('Nieprawidłowa ścieżka raportu historii pomiarów.')

    for checked_path in (root, root / relative.parts[0], candidate):
        info = checked_path.lstat()
        if _is_link_or_reparse(info):
            raise ValueError('Nie można otworzyć raportu przez dowiązanie lub punkt ponownej analizy.')
    if not stat.S_ISDIR((root / relative.parts[0]).lstat().st_mode):
        raise ValueError('Katalog raportu jest nieprawidłowy.')
    if not stat.S_ISREG(candidate.lstat().st_mode):
        raise ValueError('Plik raportu jest nieprawidłowy.')

    rows, errors = [], []
    with candidate.open('r', encoding='utf-8') as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                errors.append(f'Linia {line_number}: nieprawidłowy JSON ({exc.msg}).')
    return rows, errors
