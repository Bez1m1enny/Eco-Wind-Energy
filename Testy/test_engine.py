import unittest
import math
import json

from engine import Farm, ZonePolicy


class FarmTests(unittest.TestCase):
    def test_manual_values_persist_are_isolated_and_can_be_cleared(self):
        farm = Farm(2)
        farm.set_manual_values(1, {'active_power_kw': 900, 'wind_speed_ms': 11})
        farm.set_manual_values(2, {'wind_speed_ms': 4})
        first = farm.step()
        second = farm.step()
        self.assertEqual(first[0]['manual_fields'], ['active_power_kw', 'wind_speed_ms'])
        self.assertEqual(first[1]['manual_fields'], ['wind_speed_ms'])
        self.assertEqual(second[0]['active_power_kw'], 900)
        self.assertAlmostEqual(second[0]['energy_kwh'], 5, delta=0.0001)
        self.assertEqual(second[0]['load_pct'], 30)
        self.assertAlmostEqual(second[0]['current_a'], math.hypot(900, 90)*1000/(math.sqrt(3)*second[0]['voltage_v']), delta=0.05)
        farm.clear_manual_values(1, ['wind_speed_ms'])
        self.assertEqual(farm.get_manual_values(1), {'active_power_kw': 900})
        self.assertEqual(farm.get_manual_values(2), {'wind_speed_ms': 4})
        farm.clear_manual_values(1)
        self.assertEqual(farm.step()[0]['manual_fields'], [])
        farm.reset()
        self.assertEqual(farm.get_manual_values(2), {})

    def test_manual_validation_is_atomic_and_return_value_is_copy(self):
        farm = Farm(1)
        farm.set_manual_values(1, {'active_power_kw': 200})
        for bad in [float('nan'), float('inf'), -1, 3001, True, '2']:
            with self.assertRaises(ValueError):
                farm.set_manual_values(1, {'wind_speed_ms': 9, 'active_power_kw': bad})
            self.assertEqual(farm.get_manual_values(1), {'active_power_kw': 200})
        with self.assertRaises(ValueError):
            farm.set_manual_values(1, {'unknown': 1})
        copy = farm.get_manual_values(1)
        copy.clear()
        self.assertEqual(farm.get_manual_values(1), {'active_power_kw': 200})

    def test_independent_manual_values_and_energy_release(self):
        farm = Farm(1)
        farm.set_manual_values(1, {'active_power_kw': 360, 'energy_kwh': 100, 'current_a': 5})
        row = farm.step()[0]
        self.assertEqual(row['energy_kwh'], 100)
        self.assertEqual(row['current_a'], 5)
        self.assertEqual(row['reactive_power_kvar'], 36)
        farm.clear_manual_values(1, ['energy_kwh', 'current_a'])
        row = farm.step()[0]
        self.assertEqual(row['energy_kwh'], 101)
        self.assertNotEqual(row['current_a'], 5)
        self.assertEqual(row['manual_fields'], ['active_power_kw'])

    def test_every_manual_field_is_visible_in_record(self):
        farm = Farm(1)
        values = {key: (spec[2] + spec[3]) / 2 for key, spec in farm.MANUAL_FIELDS.items()}
        farm.set_manual_values(1, values)
        row = farm.step()[0]
        self.assertEqual(row['manual_fields'], sorted(values))
        for key, value in values.items():
            with self.subTest(field=key):
                self.assertAlmostEqual(row[key], value, delta=0.05)

    def test_repeatability_and_reset(self):
        farm = Farm(40, 123)
        first = farm.step()
        self.assertEqual(len(first), 40)
        self.assertEqual(first, Farm(40, 123).step())
        farm.set_connection(1, False)
        farm.set_anomaly(2, True)
        farm.step()
        farm.reset()
        self.assertEqual(farm.tick, 0)
        self.assertEqual(farm.history, [])
        self.assertEqual(farm.step(), first)

    def test_incidents_and_recovery(self):
        farm = Farm(2)
        farm.set_connection('01', False)
        farm.set_anomaly(2, True)
        disconnected, anomalous = farm.step()
        self.assertEqual(disconnected['state'], 'brak_lacznosci')
        self.assertEqual(disconnected['messages'], [])
        self.assertGreater(anomalous['vibration_mm_s'], 4)
        self.assertTrue(anomalous['anomaly'])
        self.assertEqual(anomalous['messages'][0]['topic'], 'ecowind/zone-a/turbina-02/telemetry')
        farm.set_connection(1, True)
        farm.set_anomaly(2, False)
        recovered = farm.step()
        self.assertEqual(recovered[0]['state'], 'monitorowanie')
        self.assertEqual(len(recovered[0]['messages']), 1)
        self.assertLess(recovered[1]['anomaly_score'], 0.8)
        self.assertFalse(recovered[1]['anomaly'])
        self.assertEqual(farm.history[0][0]['state'], 'brak_lacznosci')

    def test_telemetry_json_contains_current_record_and_manual_values(self):
        farm = Farm(1)
        farm.set_manual_values(1, {'wind_speed_ms': 12.34, 'active_power_kw': 900})
        farm.set_anomaly(1, True)
        row = farm.step()[0]
        message = row['messages'][0]
        self.assertEqual(message['topic'], 'ecowind/zone-a/turbina-01/telemetry')
        # Konwersja symuluje rzeczywiste kodowanie i odczyt standardowego JSON.
        payload = json.loads(json.dumps(message['payload'], ensure_ascii=False, allow_nan=False))
        self.assertEqual(payload['schema_version'], 1)
        self.assertEqual(payload['source'], 'symulacja')
        self.assertEqual(set(payload), (set(row) - {'messages'}) | {'schema_version', 'source'})
        for field in set(row) - {'messages'}:
            with self.subTest(field=field):
                self.assertEqual(payload[field], row[field])
        self.assertEqual(payload['wind_speed_ms'], 12.34)
        self.assertEqual(payload['active_power_kw'], 900)
        self.assertTrue(payload['anomaly'])
        self.assertIn('podwyzszone_drgania', payload['alarms'])
        row['alarms'].clear()
        self.assertIn('podwyzszone_drgania', message['payload']['alarms'])
        farm.set_connection(1, False)
        self.assertEqual(farm.step()[0]['messages'], [])
        farm.set_connection(1, True)
        self.assertEqual(len(farm.step()[0]['messages']), 1)

    def test_energy_and_three_phase_electrical_relation(self):
        farm = Farm(3)
        previous = [0.0] * 3
        for _ in range(100):
            for index, row in enumerate(farm.step()):
                delta = row['energy_kwh'] - previous[index]
                self.assertAlmostEqual(delta, row['active_power_kw'] * farm.STEP_SECONDS / 3600, delta=0.0002)
                previous[index] = row['energy_kwh']
                kva = math.hypot(row['active_power_kw'], row['reactive_power_kvar'])
                self.assertAlmostEqual(row['current_a'], kva * 1000 / (math.sqrt(3) * row['voltage_v']), delta=0.08)
                self.assertTrue(0 <= row['active_power_kw'] <= farm.RATED_POWER_KW)

    def test_weather_scenarios_and_grid_communication_are_distinct(self):
        farm = Farm(1)
        for _ in range(50):
            before = farm.step()[0]
        farm.set_connection(1, False)
        after = farm.step()[0]
        self.assertEqual(after['messages'], [])
        self.assertGreater(before['active_power_kw'], 0)
        self.assertGreater(after['active_power_kw'], 0)
        self.assertEqual(after['availability_pct'], 100)
        farm.set_wind_target(0)
        for _ in range(600):
            calm = farm.step()[0]
        self.assertLess(calm['wind_speed_ms'], 3)
        self.assertEqual(calm['active_power_kw'], 0)
        self.assertEqual(calm['operating_state'], 'postoj_slaby_wiatr')
        farm.set_wind_target(30)
        for _ in range(600):
            storm = farm.step()[0]
        self.assertGreaterEqual(storm['wind_speed_ms'], 25)
        self.assertEqual(storm['active_power_kw'], 0)
        self.assertEqual(storm['operating_state'], 'postoj_silny_wiatr')
        farm.set_wind_target(14)
        for _ in range(600):
            strong = farm.step()[0]
        self.assertGreater(strong['active_power_kw'], 2800)
        self.assertEqual(strong['operating_state'], 'produkcja')

    def test_weather_is_spatially_coherent_and_time_progresses(self):
        farm = Farm(40)
        first = farm.step()
        second = farm.step()
        self.assertEqual(first[0]['timestamp'], '2025-01-01T00:00:10Z')
        self.assertEqual(second[0]['timestamp'], '2025-01-01T00:00:20Z')
        winds = [r['wind_speed_ms'] for r in second]
        self.assertLess(max(winds) - min(winds), 2)
        self.assertTrue(all(abs(a['wind_speed_ms'] - b['wind_speed_ms']) < 1 for a, b in zip(first, second)))

    def test_anomaly_changes_health_and_recovery(self):
        healthy, damaged = Farm(1), Farm(1)
        damaged.set_anomaly(1, True)
        for _ in range(50):
            normal = healthy.step()[0]
            anomaly = damaged.step()[0]
        self.assertGreater(anomaly['vibration_mm_s'], normal['vibration_mm_s'])
        self.assertGreater(anomaly['anomaly_score'], normal['anomaly_score'])
        self.assertLess(anomaly['active_power_kw'], normal['active_power_kw'])
        self.assertEqual(anomaly['availability_pct'], 0)
        damaged.set_anomaly(1, False)
        self.assertGreater(damaged.step()[0]['availability_pct'], 0)

    def test_wind_target_validation(self):
        farm = Farm(1)
        for value in [-1, 31, True, float('nan'), '8']:
            with self.assertRaises(ValueError):
                farm.set_wind_target(value)

    def test_history_is_bounded_to_most_recent_steps(self):
        farm = Farm(1)
        for _ in range(Farm.HISTORY_LIMIT + 2):
            farm.step()
        self.assertEqual(len(farm.history), Farm.HISTORY_LIMIT)
        self.assertEqual(farm.history[0][0]['tick'], 3)
        self.assertEqual(farm.history[-1][0]['tick'], Farm.HISTORY_LIMIT + 2)

    def test_validation(self):
        for args in [(0, 123), (41, 123), (True, 123), (1, -1)]:
            with self.assertRaises(ValueError):
                Farm(*args)
        farm = Farm(1)
        for identifier in (0, 2, 'A', True):
            with self.assertRaises(ValueError):
                farm.set_connection(identifier, True)
        with self.assertRaises(ValueError):
            farm.set_anomaly(1, 1)


class ZoneTests(unittest.TestCase):
    def test_denials_override_explicit_rule(self):
        policy = ZonePolicy([('B', 'E'), ('E', 'B'), ('A', 'D'), ('D', 'A'), ('A', 'A')])
        for pair in [('B', 'E'), ('E', 'B'), ('A', 'D'), ('D', 'A')]:
            self.assertFalse(policy.check(*pair)['allowed'])
        self.assertFalse(policy.check('A', 'A', '01', '02')['allowed'])
        self.assertFalse(policy.check('A', 'A')['allowed'])
        self.assertTrue(policy.check('A', 'A', '01', '01')['allowed'])

    def test_explicit_direction_and_validation(self):
        policy = ZonePolicy([('A', 'C')])
        self.assertTrue(policy.check('A', 'C')['allowed'])
        self.assertFalse(policy.check('C', 'A')['allowed'])
        with self.assertRaises(ValueError):
            policy.check('X', 'A')


if __name__ == '__main__':
    unittest.main()
