"""Ekstrakcja cech telemetrycznych i stan czasowy dla modułu ML Eco-Wind.

Moduł korzysta wyłącznie z surowych wielkości pomiarowych i operacyjnych.
Nigdy nie odczytuje etykiet źródłowych (is_anomaly, operation_mode, edge_ai,
tinyml_quantized_int8_anomaly_score, telemetry_integrity_status) ani konfiguracji
lokalnego symulatora.
"""
import math


FAMILY_TURBINE = 'turbine'
FAMILY_SUBSTATION = 'substation'

TURBINE_SIGNATURE = frozenset({
    'wind_speed_m_s',
    'rotor_rpm',
    'active_power_mw',
    'blade_pitch_deg',
    'gearbox_oil_temp_c',
    'generator_winding_temp_c',
    'grid_breaker_status',
    'pitch_control_status',
})

SUBSTATION_SIGNATURE = frozenset({
    'total_farm_power_mw',
    'connected_turbines_online',
    'radio_link_utilization_kbps',
    'peer_connection_attempts_min',
    'station_power_status',
    'radio_link_status',
})

TURBINE_CORE_KEYS = (
    'wind_speed_m_s',
    'rotor_rpm',
    'active_power_mw',
    'blade_pitch_deg',
    'gearbox_oil_temp_c',
)

SUBSTATION_CORE_KEYS = (
    'total_farm_power_mw',
    'connected_turbines_online',
    'radio_link_utilization_kbps',
    'peer_connection_attempts_min',
)

TURBINE_FEATURES = (
    'wind_speed_m_s',
    'rotor_rpm',
    'active_power_mw',
    'blade_pitch_deg',
    'gearbox_oil_temp_c',
    'generator_winding_temp_c',
    'pitch_error_deg',
    'power_per_wind_ratio',
    'rpm_per_wind_ratio',
    'gen_temp_excess_c',
    'missing_core_count',
    'breaker_open',
    'pitch_status_code',
    'cabinet_door_open',
    'repeat_streak',
    'delta_l1_norm',
)

SUBSTATION_FEATURES = (
    'total_farm_power_mw',
    'connected_turbines_online',
    'radio_link_utilization_kbps',
    'peer_connection_attempts_min',
    'power_per_turbine_mw',
    'farm_vs_turbines_ratio',
    'missing_core_count',
    'station_power_outage',
    'radio_link_offline',
    'repeat_streak',
    'delta_l1_norm',
)

FEATURE_LABELS_PL = {
    'wind_speed_m_s': 'Prędkość wiatru (m/s)',
    'rotor_rpm': 'Obroty wirnika (obr./min)',
    'active_power_mw': 'Moc czynna (MW)',
    'blade_pitch_deg': 'Kąt łopat (°)',
    'gearbox_oil_temp_c': 'Temp. oleju przekładni (°C)',
    'generator_winding_temp_c': 'Temp. uzwojenia generatora (°C)',
    'pitch_error_deg': 'Odchyłka kąta łopat (°)',
    'power_per_wind_ratio': 'Stosunek moc / wiatr',
    'rpm_per_wind_ratio': 'Stosunek obroty / wiatr',
    'gen_temp_excess_c': 'Nadwyżka temp. generatora (°C)',
    'missing_core_count': 'Liczba brakujących metryk',
    'breaker_open': 'Wyłącznik otwarty',
    'pitch_status_code': 'Kod stanu napędu łopat',
    'cabinet_door_open': 'Otwarte drzwi szafy',
    'repeat_streak': 'Seria identycznych ramek',
    'delta_l1_norm': 'Zmiana względem poprzedniej ramki',
    'total_farm_power_mw': 'Moc farmy (MW)',
    'connected_turbines_online': 'Turbiny online',
    'radio_link_utilization_kbps': 'Wykorzystanie łącza (kb/s)',
    'peer_connection_attempts_min': 'Próby połączeń peer (1/min)',
    'power_per_turbine_mw': 'Moc na turbinę online (MW)',
    'farm_vs_turbines_ratio': 'Spójność mocy farmy i turbin',
    'station_power_outage': 'Zanik zasilania stacji',
    'radio_link_offline': 'Łącze radiowe OFFLINE',
}

SCENARIO_LABELS_PL = {
    'normal': 'Praca normalna',
    'gearbox_overheat': 'Przegrzanie przekładni',
    'gearbox_resonance': 'Rezonans przekładni',
    'generator_overheat': 'Przegrzanie generatora',
    'pitch_fault': 'Usterka ustawiania łopat',
    'grid_disconnect': 'Odłączenie od sieci',
    'telemetry_replay': 'Powtarzanie danych telemetrycznych',
    'telemetry_spoof': 'Fałszowanie danych telemetrycznych',
    'telemetry_drop': 'Usuwanie danych telemetrycznych',
    'failure': 'Zanik zasilania stacji',
    'communication_failure': 'Awaria łączności stacji',
    'cyberattack': 'Podejrzenie cyberataku (połączenia peer)',
    'unknown_anomaly': 'Nieznana anomalia (detektor OOD)',
}

SCENARIO_ALERT_TYPES_PL = {
    'gearbox_overheat': 'AWARIA',
    'gearbox_resonance': 'AWARIA',
    'generator_overheat': 'AWARIA',
    'pitch_fault': 'AWARIA',
    'grid_disconnect': 'AWARIA',
    'failure': 'AWARIA',
    'communication_failure': 'AWARIA',
    'cyberattack': 'ATAK',
    'telemetry_replay': 'ATAK',
    'telemetry_spoof': 'ATAK',
    'telemetry_drop': 'ATAK',
    'unknown_anomaly': 'ANOMALIA OOD',
}


def scenario_label(code):
    return SCENARIO_LABELS_PL.get(code, str(code))


def scenario_alert_type(code):
    return SCENARIO_ALERT_TYPES_PL.get(code) if isinstance(code, str) else None


def _num(metrics, key, default=None):
    val = metrics.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return default
    val = float(val)
    return val if math.isfinite(val) else default


def detect_device_family(record):
    """Rozpoznaj rodzinę urządzenia wyłącznie po schemacie jego metryk."""
    if not isinstance(record, dict):
        return None
    metrics = record.get('metrics')
    if not isinstance(metrics, dict) or not metrics:
        return None
    keys = set(metrics.keys())
    turbine_hits = len(keys & TURBINE_SIGNATURE)
    station_hits = len(keys & SUBSTATION_SIGNATURE)
    if turbine_hits >= 2 and turbine_hits >= station_hits:
        return FAMILY_TURBINE
    if station_hits >= 2:
        return FAMILY_SUBSTATION
    return None


def _tuples_equal(left, right):
    if left is None or right is None or len(left) != len(right):
        return False
    for a, b in zip(left, right):
        if a is None and b is None:
            continue
        if a is None or b is None:
            return False
        if abs(a - b) > 1e-9:
            return False
    return True


class TelemetryFeatureTracker:
    """Stanowy ekstraktor cech czasowych i fizycznych dla zestawów telemetrii."""

    def __init__(self):
        self._state = {}

    def reset(self):
        self._state.clear()

    def _temporal_features(self, device_id, seq, timestamp, core_tuple, scales):
        prev = self._state.get(device_id)
        if prev is None:
            self._state[device_id] = {
                'core': core_tuple,
                'seq': seq,
                'ts': timestamp,
                'streak': 0,
                'delta': 0.5,
            }
            return 0.0, 0.5

        same_sample = (
            (seq is not None and prev['seq'] is not None and seq == prev['seq'])
            or (seq is None and timestamp is not None and prev['ts'] is not None and timestamp == prev['ts'])
        )
        if same_sample:
            return float(prev['streak']), float(prev['delta'])

        if _tuples_equal(core_tuple, prev['core']):
            streak = min(10, prev['streak'] + 1)
            delta = 0.0
        else:
            streak = 0
            diffs = []
            for cur, old, scale in zip(core_tuple, prev['core'], scales):
                if cur is not None and old is not None:
                    diffs.append(abs(cur - old) / scale)
            delta = min(20.0, sum(diffs)) if diffs else 0.5

        self._state[device_id] = {
            'core': core_tuple,
            'seq': seq,
            'ts': timestamp,
            'streak': streak,
            'delta': delta,
        }
        return float(streak), round(float(delta), 5)

    def extract_turbine(self, record):
        metrics = record.get('metrics', {})
        device_id = str(record.get('device_id') or 'turbine')
        wind = _num(metrics, 'wind_speed_m_s')
        rpm = _num(metrics, 'rotor_rpm')
        power = _num(metrics, 'active_power_mw')
        pitch = _num(metrics, 'blade_pitch_deg')
        oil_temp = _num(metrics, 'gearbox_oil_temp_c')

        missing_core = sum(val is None for val in (wind, rpm, power, pitch, oil_temp))
        wind_v = 0.0 if wind is None else wind
        rpm_v = 0.0 if rpm is None else rpm
        power_v = 0.0 if power is None else power
        pitch_v = 0.0 if pitch is None else pitch
        oil_v = 60.0 if oil_temp is None else oil_temp

        baseline_gen = 55.0 + 3.0 * power_v
        gen_temp = _num(metrics, 'generator_winding_temp_c', baseline_gen)
        pitch_target = _num(metrics, 'blade_pitch_target_deg', pitch_v)
        pitch_error = abs(pitch_v - pitch_target)

        power_per_wind = (power_v / max(wind_v, 0.5)) if (wind is not None and power is not None) else 0.0
        rpm_per_wind = (rpm_v / max(wind_v, 0.5)) if (wind is not None and rpm is not None) else 0.0
        gen_temp_excess = gen_temp - baseline_gen

        breaker_raw = str(metrics.get('grid_breaker_status') or 'CLOSED_SYNCHRONIZED').upper()
        breaker_open = 1.0 if breaker_raw == 'OPEN' else (0.0 if breaker_raw == 'CLOSED_SYNCHRONIZED' else 0.5)

        pitch_status_raw = str(metrics.get('pitch_control_status') or 'OK').upper()
        pitch_status_map = {'OK': 0.0, 'FAULT': 1.0, 'SHUTDOWN': 2.0}
        pitch_status_code = pitch_status_map.get(pitch_status_raw, 1.5)

        cabinet_open = 1.0 if metrics.get('cabinet_door_open') is True else 0.0

        core_tuple = (wind, rpm, power, oil_temp)
        streak, delta = self._temporal_features(
            device_id,
            record.get('sequence_id'),
            record.get('timestamp'),
            core_tuple,
            (1.0, 0.5, 0.2, 0.5),
        )

        return [
            round(wind_v, 5),
            round(rpm_v, 5),
            round(power_v, 5),
            round(pitch_v, 5),
            round(oil_v, 5),
            round(gen_temp, 5),
            round(pitch_error, 5),
            round(power_per_wind, 5),
            round(rpm_per_wind, 5),
            round(gen_temp_excess, 5),
            float(missing_core),
            breaker_open,
            pitch_status_code,
            cabinet_open,
            streak,
            delta,
        ]

    def extract_substation(self, record, mean_turbine_power=None, observed_turbine_count=None):
        metrics = record.get('metrics', {})
        device_id = str(record.get('device_id') or 'substation_gw')
        farm_power = _num(metrics, 'total_farm_power_mw')
        online = _num(metrics, 'connected_turbines_online')
        radio = _num(metrics, 'radio_link_utilization_kbps')
        peers = _num(metrics, 'peer_connection_attempts_min')

        missing_core = sum(val is None for val in (farm_power, online, radio, peers))
        farm_v = 0.0 if farm_power is None else farm_power
        online_v = 0.0 if online is None else online
        radio_v = 0.0 if radio is None else radio
        peers_v = 0.0 if peers is None else peers

        power_per_turbine = (farm_v / max(online_v, 1.0)) if (farm_power is not None and online is not None) else 0.0
        if farm_power is not None and mean_turbine_power is not None and mean_turbine_power > 0.2:
            turbine_count = online_v if online_v > 0 else (observed_turbine_count or 40)
            expected_farm = max(1.0, mean_turbine_power * turbine_count)
            farm_vs_turbines = min(3.0, farm_v / expected_farm)
        else:
            farm_vs_turbines = 1.0

        power_status = str(metrics.get('station_power_status') or 'OK').upper()
        station_outage = 1.0 if power_status == 'OUTAGE' else (0.0 if power_status == 'OK' else 0.5)

        radio_status = str(metrics.get('radio_link_status') or 'OK').upper()
        radio_offline = 1.0 if radio_status == 'OFFLINE' else (0.0 if radio_status == 'OK' else 0.5)

        core_tuple = (farm_power, online, radio)
        streak, delta = self._temporal_features(
            device_id,
            record.get('sequence_id'),
            record.get('timestamp'),
            core_tuple,
            (2.0, 1.0, 0.5),
        )

        return [
            round(farm_v, 5),
            round(online_v, 5),
            round(radio_v, 5),
            round(peers_v, 5),
            round(power_per_turbine, 5),
            round(farm_vs_turbines, 5),
            float(missing_core),
            station_outage,
            radio_offline,
            streak,
            delta,
        ]

    def extract_snapshot(self, records):
        """Wyodrębnij pary (record, family, vector) dla wszystkich rozpoznanych urządzeń."""
        turbine_powers = []
        families = []
        for record in records:
            family = detect_device_family(record)
            families.append(family)
            if family == FAMILY_TURBINE:
                power = _num(record.get('metrics', {}), 'active_power_mw')
                if power is not None and power > 0.2:
                    turbine_powers.append(power)
        mean_turbine_power = (sum(turbine_powers) / len(turbine_powers)) if turbine_powers else None

        extracted = []
        for record, family in zip(records, families):
            if family == FAMILY_TURBINE:
                extracted.append((record, family, self.extract_turbine(record)))
            elif family == FAMILY_SUBSTATION:
                extracted.append((record, family, self.extract_substation(record, mean_turbine_power,
                                                                          len(turbine_powers))))
            else:
                extracted.append((record, None, None))
        return extracted
