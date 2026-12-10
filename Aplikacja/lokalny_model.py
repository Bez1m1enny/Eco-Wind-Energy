"""Symulowane lokalne API telemetrii farmy wiatrowej."""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time

from project_paths import PROJECT_ROOT
from devices import TURBINE_NUMBERS, TURBINES, DEVICES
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
TURBINE_FAULTS = frozenset({'gearbox_overheat', 'generator_overheat', 'pitch_fault', 'grid_disconnect'})
TURBINE_ONLY = TURBINE_FAULTS
STATION_ONLY = frozenset({'failure', 'communication_failure'})
DEFAULT = {'scenario': 'normal', 'device_id': 'wt_01_node', 'scenarios': {}}
_CONFIG_LOCK = threading.Lock()
WT01_SYNTHETIC_BASELINE = {
    'scenario_id': 'scenariusz_7',
    'scenario_code': 'S7',
    'device_id': 'wt_01_node',
    'device_name': 'Turbina Wiatrowa WT-01 (symulator lokalny)',
    'device_type': 'Wind-Edge',
    'mqtt_topic': 'ot/eco_wind/wt_01_node/telemetry',
    'security_metadata': {'encryption_ready': True, 'raw_zone': 'OT_FIELD_ZONE', 'recommended_qos': 1},
    'metrics': {'wind_speed_m_s': 11.25, 'rotor_rpm': 14.59, 'active_power_mw': 3.405,
                'blade_pitch_deg': 4.3, 'gearbox_oil_temp_c': 61.3,
                'raw_vibration_suppressed_for_bandwidth': True,
                'grid_breaker_status': 'CLOSED_SYNCHRONIZED', 'cabinet_door_open': False},
}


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


def _normalize_config(data):
    if not isinstance(data, dict):
        raise ValueError('Nieprawidłowe ustawienia.')
    # Usunięty scenariusz ze starego pliku nie może blokować uruchomienia.
    if data.get('scenario') in {'resonance', 'cyberattack', 'login_attempts'}:
        data = {**data, 'scenario': 'normal'}
    if data.get('scenario') == 'failure' and data.get('device_id') in TURBINES:
        data = {**data, 'scenario': 'normal'}
    # Konfiguracja ze starszej farmy nie może blokować lokalnego serwera.
    if data.get('device_id') in {f'wt_{n:02d}_node' for n in (7, 11, 16, 21, 27, 30, 37)}:
        data = deepcopy(DEFAULT)
    validate_selection(data.get('scenario'), data.get('device_id'))
    scenarios = data.get('scenarios')
    if scenarios is None:
        scenarios = {} if data['scenario'] == 'normal' else {data['device_id']: data['scenario']}
    if not isinstance(scenarios, dict):
        raise ValueError('Nieprawidłowe scenariusze urządzeń.')
    for device, scenario in scenarios.items():
        validate_selection(scenario, device)
    scenarios = {device: scenario for device, scenario in scenarios.items() if scenario != 'normal'}
    return {'scenario': scenarios.get(data['device_id'], 'normal'), 'device_id': data['device_id'],
            'scenarios': scenarios}


def load_config():
    if not CONFIG.exists():
        return deepcopy(DEFAULT)
    try:
        return _normalize_config(json.loads(CONFIG.read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError('Nie można odczytać ustawień lokalnej symulacji: ' + str(exc)) from exc


@contextmanager
def _locked_config():
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_LOCK, CONFIG.with_suffix('.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0, 2)
            if lock.tell() == 0:
                lock.write(b'0')
                lock.flush()
            deadline = time.monotonic() + 10
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Nie można uzyskać blokady konfiguracji symulatora.')
                    time.sleep(.05)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _write_config(config):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=CONFIG.parent, delete=False, suffix='.tmp') as stream:
            temporary = Path(stream.name)
            json.dump(config, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, CONFIG)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def save_config(scenario, device_id):
    validate_selection(scenario, device_id)
    with _locked_config():
        config = load_config()
        if scenario == 'normal':
            config['scenarios'].pop(device_id, None)
        else:
            config['scenarios'][device_id] = scenario
        config['scenario'], config['device_id'] = scenario, device_id
        _write_config(config)


def reset_config():
    """Rozpocznij nową sesję bez anomalii na wszystkich urządzeniach."""
    with _locked_config():
        _write_config(deepcopy(DEFAULT))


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
    def __init__(self, *, baselines=None, clock=None, utcnow=None):
        values = load_archived_telemetry() if baselines is None else baselines
        self.baselines = {record['device_id']: deepcopy(record) for record in values if isinstance(record, dict) and record.get('device_id')}
        if baselines is None:
            self.baselines['wt_01_node'] = deepcopy(WT01_SYNTHETIC_BASELINE)
        missing = {'wt_01_node', 'wt_04_node', 'substation_gw'} - self.baselines.keys()
        if missing:
            raise ValueError('Brak danych wzorcowych urządzeń: ' + ', '.join(sorted(missing)))
        # Nowe urządzenia są syntetycznymi wariantami WT-04, a nie odczytami z API.
        for number in TURBINE_NUMBERS:
            device_id = f'wt_{number:02d}_node'
            if device_id in self.baselines:
                continue
            record = deepcopy(self.baselines['wt_04_node'])
            record['device_id'] = device_id
            record['device_name'] = f'Turbina Wiatrowa WT-{number:02d} (symulator lokalny)'
            record['mqtt_topic'] = f'ot/eco_wind/{device_id}/telemetry'
            offset = ((number * 17) % 9 - 4) * .025
            vary_numeric(record['metrics'], 'wind_speed_m_s', offset, 2)
            vary_numeric(record['metrics'], 'rotor_rpm', offset * .4, 2)
            vary_numeric(record['metrics'], 'active_power_mw', offset * .2, 3)
            self.baselines[device_id] = record
        station = self.baselines['substation_gw']['metrics']
        station['total_farm_power_mw'] = round(sum(self.baselines[key]['metrics'].get('active_power_mw', 0)
                                                   for key in TURBINES), 3)
        station['connected_turbines_online'] = len(TURBINES)
        self.clock = clock or time.monotonic
        self.utcnow = utcnow or (lambda: datetime.now(timezone.utc))
        self.started = self.clock()

    def snapshot(self, config=None):
        if config is None:
            config = load_config()
        elif isinstance(config, dict) and 'scenarios' not in config:
            validate_selection(config.get('scenario'), config.get('device_id'))
        config = _normalize_config(config)
        tick = max(0, int(self.clock() - self.started))
        now = self.utcnow().astimezone(timezone.utc).isoformat()
        order = ('wt_01_node', 'wt_04_node', 'substation_gw',
                 *(key for key in TURBINES if key not in ('wt_01_node', 'wt_04_node')))
        records = [deepcopy(self.baselines[key]) for key in order]
        by_id = {record['device_id']: record for record in records}
        # Wszystkie turbiny korzystają z tego samego generatora zmienności;
        # różne fazy zapewniają im niezależne przebiegi.
        for number in TURBINE_NUMBERS:
            turbine = by_id[f'wt_{number:02d}_node']['metrics']
            phase = (number - 4) * .17
            wind = math.sin(tick / 11 + phase) - math.sin(phase)
            gust = math.sin(tick / 3 + phase) - math.sin(phase)
            for key, delta, digits in (
                    ('wind_speed_m_s', .9 * wind + .16 * gust, 2),
                    ('rotor_rpm', .45 * wind + .04 * gust, 2),
                    ('active_power_mw', .32 * wind + .04 * gust, 3),
                    ('blade_pitch_deg', .2 * (math.sin(tick / 19 + phase) - math.sin(phase)), 1),
                    ('gearbox_oil_temp_c', .6 * (math.sin(tick / 37 + phase) - math.sin(phase)), 1)):
                vary_numeric(turbine, key, delta, digits)
        station = by_id['substation_gw']['metrics']
        station['total_farm_power_mw'] = round(sum(by_id[key]['metrics'].get('active_power_mw', 0)
                                                   for key in TURBINES), 3)
        station['connected_turbines_online'] = len(TURBINES)
        vary_numeric(station, 'radio_link_utilization_kbps', 2 * math.sin(tick / 5), 2)
        for device_id in TURBINES:
            metrics = by_id[device_id]['metrics']
            metrics['generator_winding_temp_c'] = round(55 + 3 * metrics.get('active_power_mw', 0), 1)
            metrics['blade_pitch_target_deg'] = metrics.get('blade_pitch_deg', 0)
            metrics['pitch_control_status'] = 'OK'
        for record in records:
            # Klasyfikacja należy do przyszłego modelu, a nie do generatora danych.
            record['company'] = f'Eco-Wind Energy (farma {len(TURBINES)} turbin)'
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
        # Najpierw awarie turbin, potem stan i ewentualna manipulacja stacji.
        for target in (*TURBINES, 'substation_gw'):
            scenario = config['scenarios'].get(target, 'normal')
            if scenario == 'normal':
                continue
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
                    replay = self.baselines[target]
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
