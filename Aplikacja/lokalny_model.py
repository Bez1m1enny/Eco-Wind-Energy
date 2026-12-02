"""Symulowane lokalne API oparte na zapisach incydentu przekładni WT-01."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import time

from project_paths import PROJECT_ROOT
from telemetry_api import load_archived_telemetry
from telemetry_settings import LOCAL_NAME, LOCAL_URL

ROOT = PROJECT_ROOT
INCIDENTS = ROOT / 'Raporty' / 'Incydenty'
CONFIG = ROOT / 'ustawienia' / 'symulator_lokalny.json'
SCENARIOS = {
    'normal': 'Praca normalna',
    'gearbox_overheat': 'Przegrzanie przekładni',
    'generator_overheat': 'Przegrzanie generatora',
    'pitch_fault': 'Usterka ustawiania łopat',
    'grid_disconnect': 'Odłączenie od sieci',
    'telemetry_replay': 'Powtarzanie danych telemetrycznych',
    'telemetry_spoof': 'Fałszowanie danych telemetrycznych',
    'telemetry_drop': 'Usuwanie danych telemetrycznych',
    'failure': 'Zanik zasilania stacji',
    'communication_failure': 'Awaria łączności stacji',
}
TURBINES = {'wt_01_node': 'Turbina WT-01', 'wt_04_node': 'Turbina WT-04'}
DEVICES = {**TURBINES, 'substation_gw': 'Stacja transformatorowa'}
TURBINE_FAULTS = frozenset({'gearbox_overheat', 'generator_overheat', 'pitch_fault', 'grid_disconnect'})
TURBINE_ONLY = TURBINE_FAULTS
STATION_ONLY = frozenset({'failure', 'communication_failure'})
DEFAULT = {'scenario': 'normal', 'device_id': 'wt_01_node'}


def available_scenarios(device_id):
    return [key for key in SCENARIOS
            if not (key in TURBINE_ONLY and device_id not in TURBINES)
            and not (key in STATION_ONLY and device_id in TURBINES)]


def validate_selection(scenario, device_id):
    if scenario not in SCENARIOS or device_id not in DEVICES:
        raise ValueError('Wybierz prawidłowy scenariusz i urządzenie.')
    if scenario in TURBINE_ONLY and device_id not in TURBINES:
        raise ValueError('Ten scenariusz jest dostępny tylko dla turbin.')
    if scenario in STATION_ONLY and device_id in TURBINES:
        raise ValueError('Ten scenariusz jest dostępny tylko dla stacji.')


def load_config():
    if not CONFIG.exists():
        return dict(DEFAULT)
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('Nieprawidłowe ustawienia.')
        # Usunięty scenariusz ze starego pliku nie może blokować uruchomienia.
        if data.get('scenario') in {'resonance', 'cyberattack', 'login_attempts'}:
            data = {**data, 'scenario': 'normal'}
        if data.get('scenario') == 'failure' and data.get('device_id') in TURBINES:
            data = {**data, 'scenario': 'normal'}
        validate_selection(data.get('scenario'), data.get('device_id'))
        return {'scenario': data['scenario'], 'device_id': data['device_id']}
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError('Nie można odczytać ustawień lokalnej symulacji: ' + str(exc)) from exc


def save_config(scenario, device_id):
    validate_selection(scenario, device_id)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=CONFIG.parent, delete=False, suffix='.tmp') as stream:
            temporary = Path(stream.name)
            json.dump({'scenario': scenario, 'device_id': device_id}, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, CONFIG)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def incident_frames(directory=INCIDENTS):
    """Wczytaj oryginalne odczyty WT-01, pomijając późniejsze symulacje."""
    normal = deque(maxlen=1500)
    directory = Path(directory)
    if not directory.exists():
        return []
    for path in sorted(directory.glob('*.jsonl')):
        try:
            with path.open(encoding='utf-8-sig') as stream:
                for line in stream:
                    try:
                        item = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if (isinstance(item, dict) and item.get('typ') == 'INFORMACJE_O_RAPORCIE'
                            and item.get('symulacja') is True):
                        break
                    if not isinstance(item, dict) or item.get('typ') != 'TELEMETRIA':
                        continue
                    payload = item.get('odpowiedz_api')
                    if not isinstance(payload, dict) or payload.get('simulation'):
                        continue
                    records = payload.get('data', [])
                    if isinstance(records, dict):
                        records = [records]
                    if not isinstance(records, list):
                        continue
                    for record in records:
                        if (not isinstance(record, dict) or record.get('device_id') != 'wt_01_node'
                                or record.get('simulation') or not isinstance(record.get('metrics'), dict)):
                            continue
                        if record.get('operation_mode') == 'normal' and record.get('is_anomaly') is False:
                            normal.append(record)
        except (OSError, UnicodeError):
            continue
    return list(normal)


def vary_numeric(metrics, key, delta, digits, *, maximum=None):
    """Zmień istniejący pomiar liczbowy, zachowując jego zakres."""
    value = metrics.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return
    updated = max(0.0, value + delta)
    if maximum is not None:
        updated = min(maximum, updated)
    metrics[key] = round(updated, digits)


class LocalTelemetryModel:
    def __init__(self, *, normal_frames=None, baselines=None, clock=None, utcnow=None):
        self.normal = list(incident_frames() if normal_frames is None else normal_frames)
        values = load_archived_telemetry() if baselines is None else baselines
        self.baselines = {record['device_id']: deepcopy(record) for record in values if isinstance(record, dict) and record.get('device_id')}
        missing = {'wt_01_node', 'wt_04_node', 'substation_gw'} - self.baselines.keys()
        if missing:
            raise ValueError('Brak danych wzorcowych urządzeń: ' + ', '.join(sorted(missing)))
        self.clock = clock or time.monotonic
        self.utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self.started = self.clock()

    def snapshot(self, config=None):
        config = load_config() if config is None else config
        scenario, target = config.get('scenario'), config.get('device_id')
        validate_selection(scenario, target)
        tick = max(0, int(self.clock() - self.started))
        now = self.utcnow().astimezone(timezone.utc).isoformat()
        records = [deepcopy(self.baselines[key]) for key in ('wt_01_node', 'wt_04_node', 'substation_gw')]
        by_id = {record['device_id']: record for record in records}
        if self.normal:
            ref = self.normal[tick % len(self.normal)]
            by_id['wt_01_node']['metrics'] = deepcopy(ref['metrics'])
        # WT-04 i stacja mają tylko pojedyncze próbki wzorcowe. Dodajemy
        # powolne, deterministyczne zmiany, nie modyfikując pliku archiwum.
        turbine = by_id['wt_04_node']['metrics']
        wind = math.sin(tick / 11)
        gust = math.sin(tick / 3)
        for key, delta, digits in (
                ('wind_speed_m_s', .9 * wind + .16 * gust, 2),
                ('rotor_rpm', .45 * wind + .04 * gust, 2),
                ('active_power_mw', .32 * wind + .04 * gust, 3),
                ('blade_pitch_deg', .2 * math.sin(tick / 19), 1),
                ('gearbox_oil_temp_c', .6 * math.sin(tick / 37), 1)):
            vary_numeric(turbine, key, delta, digits)
        station = by_id['substation_gw']['metrics']
        vary_numeric(station, 'total_farm_power_mw', 4.8 * wind + .6 * gust, 3)
        vary_numeric(station, 'radio_link_utilization_kbps', 2 * math.sin(tick / 5), 2)
        for device_id in TURBINES:
            metrics = by_id[device_id]['metrics']
            metrics['generator_winding_temp_c'] = round(55 + 3 * metrics.get('active_power_mw', 0), 1)
            metrics['blade_pitch_target_deg'] = metrics.get('blade_pitch_deg', 0)
            metrics['pitch_control_status'] = 'OK'
        for record in records:
            # Klasyfikacja należy do przyszłego modelu, a nie do generatora danych.
            record['metrics'].pop('tinyml_quantized_int8_anomaly_score', None)
            record['metrics'].pop('telemetry_integrity_status', None)
            record.pop('is_anomaly', None)
            record.pop('security_alert', None)
            record.pop('edge_ai', None)
            record['timestamp'] = now
            record['sequence_id'] = tick
            record['operation_mode'] = 'normal'
            record['simulation'] = {'simulated': True}
        by_id['substation_gw']['metrics'].update({'station_power_status': 'OK', 'radio_link_status': 'OK'})
        device = by_id[target]
        original_power = device['metrics'].get('active_power_mw', 0) if target in TURBINES else 0
        if scenario in TURBINE_FAULTS:
            metrics = device['metrics']
            if scenario == 'gearbox_overheat':
                metrics['gearbox_oil_temp_c'] = round(90 + 1.5 * math.sin(tick / 8), 1)
                metrics['active_power_mw'] = round(original_power * .75, 3)
                metrics['rotor_rpm'] = round(metrics.get('rotor_rpm', 0) * .9, 2)
            elif scenario == 'generator_overheat':
                metrics['generator_winding_temp_c'] = round(115 + 2 * math.sin(tick / 8), 1)
                metrics['active_power_mw'] = round(original_power * .55, 3)
                metrics['rotor_rpm'] = round(metrics.get('rotor_rpm', 0) * .9, 2)
            elif scenario == 'pitch_fault':
                metrics['blade_pitch_deg'] = 20.0
                metrics['pitch_control_status'] = 'FAULT'
                metrics['active_power_mw'] = round(original_power * .3, 3)
                metrics['rotor_rpm'] = round(metrics.get('rotor_rpm', 0) * .65, 2)
            else:
                metrics.update({'active_power_mw': 0.0, 'rotor_rpm': 0.0, 'blade_pitch_deg': 90.0,
                                'blade_pitch_target_deg': 90.0, 'pitch_control_status': 'SHUTDOWN',
                                'grid_breaker_status': 'OPEN'})
        elif scenario in ('telemetry_replay', 'telemetry_spoof', 'telemetry_drop'):
            metrics = device['metrics']
            if scenario == 'telemetry_replay':
                # Ta sama wcześniejsza próbka jest wielokrotnie podawana z czasem odbioru.
                replay = self.normal[0] if target == 'wt_01_node' and self.normal else self.baselines[target]
                replay_metrics = replay.get('metrics', {})
                keys = ('wind_speed_m_s', 'rotor_rpm', 'active_power_mw', 'gearbox_oil_temp_c') if target in TURBINES else ('total_farm_power_mw', 'connected_turbines_online', 'radio_link_utilization_kbps')
                for key in keys:
                    if key in replay_metrics:
                        metrics[key] = replay_metrics[key]
            elif scenario == 'telemetry_spoof':
                if target in TURBINES:
                    metrics['wind_speed_m_s'] = round(24 + math.sin(tick / 8), 2)
                else:
                    power = metrics.get('total_farm_power_mw', 0)
                    metrics['total_farm_power_mw'] = round(power * .4, 3)
            else:
                removed = ('wind_speed_m_s', 'active_power_mw') if target in TURBINES else ('total_farm_power_mw', 'connected_turbines_online')
                for key in removed:
                    metrics.pop(key, None)
        elif scenario == 'failure':
            device['metrics'].update({'total_farm_power_mw': 0.0, 'connected_turbines_online': 0,
                                      'radio_link_utilization_kbps': 0.0, 'peer_connection_attempts_min': 0,
                                      'station_power_status': 'OUTAGE', 'radio_link_status': 'OFFLINE'})
        elif scenario == 'communication_failure':
            device['metrics'].update({'connected_turbines_online': 0, 'radio_link_utilization_kbps': 0.0,
                                      'peer_connection_attempts_min': 30, 'radio_link_status': 'OFFLINE'})
        if target in TURBINES and scenario in TURBINE_FAULTS:
            station = by_id['substation_gw']['metrics']
            lost_power = max(0, original_power - device['metrics'].get('active_power_mw', original_power))
            station['total_farm_power_mw'] = round(max(0, station.get('total_farm_power_mw', 0) - lost_power), 3)
        return {'status': 'ok', 'scenario_id': 'scenariusz_7', 'generated_at': now,
                'simulation': {'simulated': True, 'source': 'lokalny_symulator'}, 'data': records}
