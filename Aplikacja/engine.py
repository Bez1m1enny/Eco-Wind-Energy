"""Syntetyczny model 40 turbin; dane nie są pomiarami ani sterowaniem.

Jeden krok to 10 sekund czasu modelu. Wartości nie są kalibrowane do
konkretnej turbiny. Utrata łączności nie jest awarią zasilania; rekord
w stanie rozłączenia pokazuje znany symulatorowi stan ukryty urządzenia.
"""
import math
import random
from datetime import datetime, timedelta, timezone


def _integer(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} musi być liczbą całkowitą w zakresie {minimum}–{maximum}.")
    return value


def _clamp(value, low, high):
    return max(low, min(high, value))


def _angle_step(current, target, maximum):
    difference = (target - current + 180) % 360 - 180
    return (current + _clamp(difference, -maximum, maximum)) % 360


class Farm:
    """Model poglądowy turbiny o mocy znamionowej 3 MW przy 690 V."""
    HISTORY_LIMIT = 1000
    STEP_SECONDS = 10
    RATED_POWER_KW = 3000
    START_TIME = datetime(2025, 1, 1, tzinfo=timezone.utc)
    # Zakresy edytora symulacji, nie specyfikacja rzeczywistego urządzenia.
    MANUAL_FIELDS = {
        'wind_speed_ms': ('Prędkość wiatru', 'm/s', 0, 60),
        'wind_direction_deg': ('Kierunek wiatru', '°', 0, 360),
        'ambient_temp_c': ('Temperatura otoczenia', '°C', -50, 60),
        'pressure_hpa': ('Ciśnienie', 'hPa', 800, 1100),
        'rotor_rpm': ('Obroty wirnika', 'obr./min', 0, 30),
        'generator_rpm': ('Obroty generatora', 'obr./min', 0, 3000),
        'pitch_deg': ('Kąt łopat', '°', 0, 90),
        'yaw_deg': ('Kierunek gondoli', '°', 0, 360),
        'active_power_kw': ('Moc czynna', 'kW', 0, 3000),
        'reactive_power_kvar': ('Moc bierna', 'kvar', -3000, 3000),
        'voltage_v': ('Napięcie', 'V', 1, 1000),
        'current_a': ('Prąd', 'A', 0, 10000),
        'frequency_hz': ('Częstotliwość', 'Hz', 0, 60),
        'power_factor': ('Współczynnik mocy', '—', 0, 1),
        'energy_kwh': ('Energia', 'kWh', 0, 1000000000),
        'load_pct': ('Obciążenie', '%', 0, 100),
        'vibration_mm_s': ('Drgania', 'mm/s', 0, 100),
        'gearbox_temp_c': ('Temperatura przekładni', '°C', -50, 200),
        'generator_temp_c': ('Temperatura generatora', '°C', -50, 200),
        'bearing_temp_c': ('Temperatura łożyska', '°C', -50, 200),
        'availability_pct': ('Dostępność', '%', 0, 100),
        'anomaly_score': ('Wynik anomalii', '—', 0, 1),
    }

    def __init__(self, count=40, seed=123, turbine_numbers=None):
        self.count = _integer(count, "Liczba turbin", 1, 40)
        self.seed = _integer(seed, "Seed", 0, 4294967295)
        numbers = tuple(range(1, self.count + 1)) if turbine_numbers is None else tuple(turbine_numbers)
        if len(numbers) != self.count or len(set(numbers)) != self.count:
            raise ValueError('Identyfikatory turbin muszą być unikalne i zgodne z liczbą turbin.')
        self.turbine_numbers = tuple(_integer(number, 'Numer turbiny', 1, 40) for number in numbers)
        self.reset()

    def reset(self):
        self._random = random.Random(self.seed)
        self.tick = 0
        self.wind = 8.0
        self.wind_target = 8.0
        self.direction = 255.0
        self.pressure = 1013.0
        self.turbines = []
        for i in self.turbine_numbers:
            self.turbines.append({
                "id": f"{i:02d}", "connected": True, "anomaly": False,
                "_wind_offset": self._random.uniform(-0.7, 0.7),
                "_wind_local": 8.0, "_direction_offset": self._random.uniform(-5, 5),
                "_yaw": 255.0, "_rotor": 10.0, "_power": 0.0,
                "_pitch": 1.0, "_energy": 0.0, "_available_steps": 0,
                "_gearbox_temp": 38.0, "_generator_temp": 37.0, "_bearing_temp": 32.0,
                "_manual": {},
            })
        self.history = []

    def _turbine(self, identifier):
        if isinstance(identifier, bool):
            raise ValueError("Nieprawidłowy identyfikator turbiny.")
        if isinstance(identifier, str):
            if not identifier.isascii() or not identifier.isdigit():
                raise ValueError("Nieprawidłowy identyfikator turbiny.")
            identifier = int(identifier)
        _integer(identifier, "Numer turbiny", 1, 40)
        for turbine in self.turbines:
            if int(turbine['id']) == identifier:
                return turbine
        raise ValueError('Nieprawidłowy identyfikator turbiny.')

    def set_connection(self, identifier, connected):
        if not isinstance(connected, bool):
            raise ValueError("Stan połączenia musi być wartością logiczną.")
        self._turbine(identifier)["connected"] = connected

    def set_anomaly(self, identifier, active):
        if not isinstance(active, bool):
            raise ValueError("Stan anomalii musi być wartością logiczną.")
        self._turbine(identifier)["anomaly"] = active

    def set_wind_target(self, value):
        """Ustaw docelową prędkość wiatru w m/s; model zmienia ją stopniowo."""
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 30:
            raise ValueError("Docelowy wiatr musi należeć do zakresu 0–30 m/s.")
        self.wind_target = float(value)

    def get_manual_values(self, identifier):
        """Zwróć kopię aktywnych wartości ręcznych wybranej turbiny."""
        return dict(self._turbine(identifier)['_manual'])

    def set_manual_values(self, identifier, values):
        """Ustaw wartości na kolejnych krokach; cała operacja jest atomowa."""
        turbine = self._turbine(identifier)
        if not isinstance(values, dict):
            raise ValueError('Wartości ręczne muszą być słownikiem.')
        validated = {}
        for key, value in values.items():
            if key not in self.MANUAL_FIELDS:
                raise ValueError(f'Nieznany parametr: {key}.')
            label, unit, low, high = self.MANUAL_FIELDS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{label} musi być liczbą w zakresie {low}–{high} {unit}.')
            validated[key] = float(value)
        turbine['_manual'].update(validated)

    def clear_manual_values(self, identifier, fields=None):
        """Przywróć generowanie wybranych lub wszystkich parametrów."""
        turbine = self._turbine(identifier)
        if fields is None:
            turbine['_manual'].clear()
            return
        if not isinstance(fields, (list, tuple, set)) or any(field not in self.MANUAL_FIELDS for field in fields):
            raise ValueError('Nieprawidłowa lista parametrów.')
        for field in fields:
            turbine['_manual'].pop(field, None)

    def step(self):
        """Zwróć odczyty każdego modelowanego urządzenia i zapamiętaj krok."""
        self.tick += 1
        rnd = self._random
        # Wspólny, płynny układ pogodowy i indywidualne odchylenia lokalne.
        self.wind = _clamp(self.wind + 0.018 * (self.wind_target - self.wind) + rnd.gauss(0, 0.16), 0, 30)
        self.direction = (self.direction + rnd.gauss(0, 0.45)) % 360
        self.pressure = _clamp(self.pressure + 0.006 * (1013 - self.pressure) + rnd.gauss(0, 0.025), 970, 1040)
        elapsed_hours = self.tick * self.STEP_SECONDS / 3600
        ambient = 11 + 4 * math.sin(2 * math.pi * (elapsed_hours / 24 - 0.25))
        timestamp = (self.START_TIME + timedelta(seconds=self.tick * self.STEP_SECONDS)).isoformat().replace('+00:00', 'Z')
        records = []
        for t in self.turbines:
            manual = t['_manual']
            t['_wind_local'] += 0.16 * (self.wind + t['_wind_offset'] - t['_wind_local']) + rnd.gauss(0, 0.035)
            wind = manual.get('wind_speed_ms', _clamp(t['_wind_local'], 0, 30))
            direction = manual.get('wind_direction_deg', (self.direction + t['_direction_offset'] + rnd.gauss(0, 0.4)) % 360)
            t['_yaw'] = _angle_step(t['_yaw'], direction, 1.0)
            t['_yaw'] = manual.get('yaw_deg', t['_yaw'])
            yaw_error = abs((direction - t['_yaw'] + 180) % 360 - 180)
            operating = 3 <= wind < 25
            # Przykładowa krzywa 3 MW: start 3 m/s, moc znamionowa 12 m/s.
            fraction = _clamp((wind ** 3 - 3 ** 3) / (12 ** 3 - 3 ** 3), 0, 1) if operating else 0
            target_power = self.RATED_POWER_KW * fraction * max(0, math.cos(math.radians(yaw_error))) ** 3
            if t['anomaly']:
                target_power *= 0.75  # poglądowe ograniczenie mocy przy alarmie
            # Ograniczenie rampy mocy, lecz zerowanie przy postoju ochronnym.
            t['_power'] = _clamp(target_power, max(0, t['_power'] - 150), min(self.RATED_POWER_KW, t['_power'] + 150)) if operating else 0
            t['_power'] = manual.get('active_power_kw', t['_power'])
            load = t['_power'] / self.RATED_POWER_KW
            target_rotor = _clamp(5 + (wind - 3) * 1.2, 5, 15) if operating else 0
            t['_rotor'] += _clamp(target_rotor - t['_rotor'], -1.2, 1.2)
            t['_rotor'] = manual.get('rotor_rpm', t['_rotor'])
            target_pitch = (min(25, max(0, (wind - 12) * 2.5)) if operating else 90)
            t['_pitch'] += _clamp(target_pitch - t['_pitch'], -5, 5)
            t['_pitch'] = manual.get('pitch_deg', t['_pitch'])
            reactive = manual.get('reactive_power_kvar', t['_power'] * 0.10)
            voltage = manual.get('voltage_v', _clamp(690 + rnd.gauss(0, 2.0), 660, 720))
            apparent = math.hypot(t['_power'], reactive)
            current = manual.get('current_a', apparent * 1000 / (math.sqrt(3) * voltage))
            power_factor = manual.get('power_factor', t['_power'] / apparent if apparent else 1.0)
            frequency = manual.get('frequency_hz', _clamp(50 + rnd.gauss(0, 0.012), 49.8, 50.2))
            vibration = manual.get('vibration_mm_s', max(0, 0.7 + 1.3 * load + rnd.gauss(0, 0.08) + (4.5 if t['anomaly'] else 0)))
            local_ambient = manual.get('ambient_temp_c', ambient)
            for field, target in [('_gearbox_temp', local_ambient + 18 + 28 * load + (12 if t['anomaly'] else 0)),
                                  ('_generator_temp', local_ambient + 15 + 36 * load),
                                  ('_bearing_temp', local_ambient + 13 + 20 * load + (8 if t['anomaly'] else 0))]:
                t[field] += 0.015 * (target - t[field])
                t[field] = manual.get(field[1:] + '_c', t[field])
            t['_energy'] += t['_power'] * self.STEP_SECONDS / 3600
            t['_energy'] = manual.get('energy_kwh', t['_energy'])
            # Niski wiatr nie jest niedostępnością. Utrata łączności też nie.
            if not t['anomaly']:
                t['_available_steps'] += 1
            availability = manual.get('availability_pct', 100 * t['_available_steps'] / self.tick)
            score = manual.get('anomaly_score', _clamp((vibration - 1.0) / 5.0, 0, 1))
            name = f"turbina-{t['id']}"
            base = f"ecowind/zone-a/{name}"
            # Łączność i stan produkcji to niezależne wielkości.
            state = 'monitorowanie' if t['connected'] else 'brak_lacznosci'
            op_state = ('ograniczenie_mocy' if t['anomaly'] else 'produkcja') if operating else ('postoj_silny_wiatr' if wind >= 25 else 'postoj_slaby_wiatr')
            alarms = (['podwyzszone_drgania'] if t['anomaly'] else []) + (['brak_lacznosci'] if not t['connected'] else [])
            record = {
                'tick': self.tick, 'timestamp': timestamp, 'turbine': name,
                'connected': t['connected'], 'anomaly': t['anomaly'], 'state': state,
                'operating_state': op_state, 'alarms': alarms, 'anomaly_score': round(score, 3),
                'wind_speed_ms': round(wind, 2), 'wind_direction_deg': round(direction, 1),
                'ambient_temp_c': round(local_ambient, 1), 'pressure_hpa': round(manual.get('pressure_hpa', self.pressure), 1),
                'rotor_rpm': round(t['_rotor'], 2), 'generator_rpm': round(manual.get('generator_rpm', t['_rotor'] * 100), 1),
                'pitch_deg': round(t['_pitch'], 1), 'yaw_deg': round(t['_yaw'], 1),
                'active_power_kw': round(t['_power'], 2), 'reactive_power_kvar': round(reactive, 2),
                'voltage_v': round(voltage, 2), 'current_a': round(current, 2),
                'frequency_hz': round(frequency, 3), 'power_factor': round(power_factor, 4),
                'energy_kwh': round(t['_energy'], 4), 'load_pct': round(manual.get('load_pct', load * 100), 1),
                'vibration_mm_s': round(vibration, 2), 'gearbox_temp_c': round(t['_gearbox_temp'], 1),
                'generator_temp_c': round(t['_generator_temp'], 1), 'bearing_temp_c': round(t['_bearing_temp'], 1),
                'availability_pct': round(availability, 2),
                'manual_fields': sorted(manual),
            }
            # Jeden spójny dokument JSON: te same wartości, które widzi operator.
            # Kopie list zapobiegają zmianie treści wiadomości przez edycję rekordu.
            payload = {
                'schema_version': 1,
                'source': 'symulacja',
                **{key: list(value) if isinstance(value, list) else value
                   for key, value in record.items()},
            }
            record['messages'] = (
                [{'topic': f'{base}/telemetry', 'payload': payload}]
                if t['connected'] else []
            )
            records.append(record)
        self.history.append(records)
        if len(self.history) > self.HISTORY_LIMIT:
            del self.history[0]
        return records


class ZonePolicy:
    """Uproszczona, kierunkowa polityka stref; nie konfiguruje sieci."""
    ZONES = frozenset("ABCDE")

    def __init__(self, allowed_flows=None):
        self.allowed_flows = set()
        for pair in allowed_flows or ():
            try:
                source, target = pair
            except (ValueError, TypeError):
                raise ValueError("Reguła musi zawierać parę stref.") from None
            self._validate(source, target)
            self.allowed_flows.add((source, target))

    @classmethod
    def _validate(cls, source, target):
        if not isinstance(source, str) or not isinstance(target, str) or source not in cls.ZONES or target not in cls.ZONES:
            raise ValueError("Strefa musi należeć do A, B, C, D lub E.")

    def check(self, source, target, source_id=None, target_id=None):
        self._validate(source, target)
        if frozenset((source, target)) == frozenset(("B", "E")):
            return {"allowed": False, "reason": "Brak bezpośredniego połączenia stref B i E"}
        if frozenset((source, target)) == frozenset(("A", "D")):
            return {"allowed": False, "reason": "Brak bezpośredniego połączenia stref A i D"}
        if source == target == "A" and (not isinstance(source_id, str) or not source_id.strip() or not isinstance(target_id, str) or not target_id.strip() or source_id != target_id):
            return {"allowed": False, "reason": "Brak potwierdzenia, że punkty należą do tej samej turbiny"}
        if (source, target) in self.allowed_flows:
            return {"allowed": True, "reason": "Jawnie dozwolony kierunek"}
        return {"allowed": False, "reason": "Brak jawnej reguły zezwalającej"}
