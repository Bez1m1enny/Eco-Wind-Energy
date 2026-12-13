"""Testy hybrydowego modułu uczenia maszynowego (Isolation Forest + Random Forest) i integracji SCADA."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from queue import Queue
import tempfile
import time
import unittest
from unittest.mock import patch

from app import EcoWindApp
from historia_pomiarow import MeasurementHistoryManager
from lokalny_model import LocalTelemetryModel
from ml_algorithms import IsolationForest, RandomForestClassifier, stratified_group_split
from ml_detector import DEFAULT_MODEL_PATH, HybridTelemetryAnalyzer
from ml_features import (
    FAMILY_SUBSTATION,
    FAMILY_TURBINE,
    TelemetryFeatureTracker,
    detect_device_family,
)
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from train_ml import train_and_save_model


class MLAlgorithmTests(unittest.TestCase):
    def test_isolation_forest_separates_normal_cluster_from_outliers_and_roundtrips(self):
        normal = [[10.0 + (i % 7) * 0.15, 50.0 + (i % 5) * 0.3, 3.0 + (i % 4) * 0.05] for i in range(180)]
        model = IsolationForest(n_estimators=50, max_samples=64, contamination=0.01, random_state=7)
        model.fit(normal)
        restored = IsolationForest.from_dict(json.loads(json.dumps(model.to_dict())))

        inlier_flag, inlier_score = restored.predict_anomaly([10.3, 50.6, 3.05])
        outlier_flag, outlier_score = restored.predict_anomaly([45.0, 140.0, 0.0])
        self.assertFalse(inlier_flag)
        self.assertTrue(outlier_flag)
        self.assertGreater(outlier_score, inlier_score)

    def test_random_forest_learns_multiclass_boundaries_and_roundtrips(self):
        X, y = [], []
        for i in range(45):
            X.append([1.0 + i * 0.02, 1.0 + (i % 3) * 0.1])
            y.append('normal')
            X.append([10.0 + i * 0.02, 1.0 + (i % 3) * 0.1])
            y.append('overheat')
            X.append([1.0 + i * 0.02, 10.0 + (i % 3) * 0.1])
            y.append('fault')
        rf = RandomForestClassifier(n_estimators=25, max_depth=6, random_state=11).fit(X, y)
        restored = RandomForestClassifier.from_dict(json.loads(json.dumps(rf.to_dict())))

        self.assertEqual(restored.predict([1.3, 1.1]), 'normal')
        self.assertEqual(restored.predict([10.4, 1.1]), 'overheat')
        self.assertEqual(restored.predict([1.2, 10.2]), 'fault')
        probs = restored.predict_proba([10.4, 1.1])
        self.assertAlmostEqual(sum(probs.values()), 1.0, places=3)
        self.assertGreater(probs['overheat'], 0.8)
        self.assertEqual(len(restored.feature_importances), 2)
        self.assertAlmostEqual(sum(restored.feature_importances), 1.0, places=3)

    def test_stratified_group_split_keeps_episodes_disjoint(self):
        X = [[float(i)] for i in range(40)]
        y = ['normal'] * 20 + ['fault'] * 20
        groups = [f'n{i // 5}' for i in range(20)] + [f'f{(i - 20) // 5}' for i in range(20, 40)]
        train_idx, test_idx = stratified_group_split(X, y, groups, test_size=0.25, random_state=3)
        train_groups = {groups[i] for i in train_idx}
        test_groups = {groups[i] for i in test_idx}
        self.assertEqual(train_groups & test_groups, set())
        self.assertEqual({y[i] for i in test_idx}, {'normal', 'fault'})


class MLFeatureTests(unittest.TestCase):
    def test_detect_device_family_ignores_unrelated_records(self):
        self.assertIsNone(detect_device_family({'device_id': 'ndt_ut_02', 'metrics': {'value': 1}}))
        self.assertEqual(
            detect_device_family({'device_id': 'wt_01_node', 'metrics': {'wind_speed_m_s': 11.0, 'rotor_rpm': 14.5}}),
            FAMILY_TURBINE,
        )
        self.assertEqual(
            detect_device_family({'device_id': 'substation_gw', 'metrics': {'total_farm_power_mw': 130.0, 'connected_turbines_online': 40}}),
            FAMILY_SUBSTATION,
        )

    def test_temporal_tracker_detects_replay_but_ignores_same_sequence_refresh(self):
        tracker = TelemetryFeatureTracker()
        base = {
            'device_id': 'wt_01_node',
            'timestamp': '2026-12-03T12:00:00+00:00',
            'sequence_id': 10,
            'metrics': {
                'wind_speed_m_s': 11.2,
                'rotor_rpm': 14.5,
                'active_power_mw': 3.3,
                'blade_pitch_deg': 4.1,
                'gearbox_oil_temp_c': 61.0,
            },
        }
        v0 = tracker.extract_turbine(base)
        self.assertEqual(v0[14], 0.0)  # repeat_streak

        # Ponowne odczytanie tej samej próbki (ten sam sequence_id) nie może podbijać replay.
        v_dup = tracker.extract_turbine(deepcopy(base))
        self.assertEqual(v_dup[14], 0.0)

        # Nowe sequence_id z identycznymi pomiarami oznacza powtarzanie telemetrii (replay).
        for step in (11, 12, 13):
            nxt = deepcopy(base)
            nxt['sequence_id'] = step
            nxt['timestamp'] = f'2026-12-03T12:00:0{step - 10}+00:00'
            vec = tracker.extract_turbine(nxt)
        self.assertEqual(vec[14], 3.0)
        self.assertEqual(vec[15], 0.0)

    def test_features_ignore_source_labels_and_tinyml_score(self):
        tracker_a = TelemetryFeatureTracker()
        tracker_b = TelemetryFeatureTracker()
        rec_a = {
            'device_id': 'wt_01_node',
            'sequence_id': 1,
            'operation_mode': 'normal',
            'is_anomaly': False,
            'metrics': {
                'wind_speed_m_s': 11.0,
                'rotor_rpm': 14.2,
                'active_power_mw': 3.2,
                'blade_pitch_deg': 4.0,
                'gearbox_oil_temp_c': 61.0,
                'tinyml_quantized_int8_anomaly_score': 0.02,
                'telemetry_integrity_status': 'OK',
            },
        }
        rec_b = deepcopy(rec_a)
        rec_b['operation_mode'] = 'simulated_gearbox_overheat'
        rec_b['is_anomaly'] = True
        rec_b['metrics']['tinyml_quantized_int8_anomaly_score'] = 0.99
        rec_b['metrics']['telemetry_integrity_status'] = 'SUSPECTED'
        self.assertEqual(tracker_a.extract_turbine(rec_a), tracker_b.extract_turbine(rec_b))


class HybridModelEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if DEFAULT_MODEL_PATH.is_file():
            cls.analyzer = HybridTelemetryAnalyzer.load(DEFAULT_MODEL_PATH)
        else:
            cls.analyzer = train_and_save_model()

    def setUp(self):
        self.analyzer.reset_state()

    def test_default_model_exists_and_meets_quality_thresholds(self):
        self.assertTrue(DEFAULT_MODEL_PATH.is_file())
        status = self.analyzer.snapshot_status()
        self.assertTrue(status['loaded'])
        for family in (FAMILY_TURBINE, FAMILY_SUBSTATION):
            fmeta = status['families'][family]['metadata']
            self.assertGreaterEqual(fmeta['classification_metrics']['accuracy'], 0.95)
            self.assertGreaterEqual(fmeta['classification_metrics']['macro_f1'], 0.95)
            self.assertLessEqual(fmeta['binary_anomaly_metrics']['fpr'], 0.03)
            self.assertGreaterEqual(fmeta['isolation_forest_metrics']['unseen_ood_recall'], 0.85)

    def test_hybrid_analyzer_detects_all_local_simulator_scenarios(self):
        base_time = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
        cases = [
            ('wt_01_node', 'normal', False, 'normal'),
            ('wt_04_node', 'normal', False, 'normal'),
            ('wt_01_node', 'gearbox_overheat', True, 'gearbox_overheat'),
            ('wt_04_node', 'generator_overheat', True, 'generator_overheat'),
            ('wt_01_node', 'pitch_fault', True, 'pitch_fault'),
            ('wt_04_node', 'grid_disconnect', True, 'grid_disconnect'),
            ('wt_01_node', 'telemetry_spoof', True, 'telemetry_spoof'),
            ('wt_04_node', 'telemetry_drop', True, 'telemetry_drop'),
            ('wt_01_node', 'telemetry_replay', True, 'telemetry_replay'),
            ('substation_gw', 'normal', False, 'normal'),
            ('substation_gw', 'failure', True, 'failure'),
            ('substation_gw', 'communication_failure', True, 'communication_failure'),
            ('substation_gw', 'telemetry_spoof', True, 'telemetry_spoof'),
            ('substation_gw', 'telemetry_drop', True, 'telemetry_drop'),
            ('substation_gw', 'telemetry_replay', True, 'telemetry_replay'),
        ]
        for device_id, scenario, expected_anom, expected_class in cases:
            with self.subTest(device_id=device_id, scenario=scenario):
                self.analyzer.reset_state()
                clock = [25.0]
                sim = LocalTelemetryModel(
                    clock=lambda c=clock: c[0],
                    utcnow=lambda c=clock: base_time + timedelta(seconds=c[0]),
                )
                sim.started = 0.0
                steps = 5 if scenario == 'telemetry_replay' else 2
                result = None
                for step in range(steps):
                    clock[0] = 25.0 + step
                    raw = sim.snapshot({'scenario': scenario, 'device_id': device_id})
                    # Sam symulator nadal nie może wystawiać is_anomaly.
                    self.assertTrue(all('is_anomaly' not in rec for rec in raw['data']))
                    result = self.analyzer.analyze_payload(raw)
                by_id = {rec['device_id']: rec for rec in result['data']}
                target_rec = by_id[device_id]
                self.assertEqual(target_rec['is_anomaly'], expected_anom)
                self.assertEqual(target_rec['ml_analysis']['predicted_class'], expected_class)
                self.assertIn('ml_anomaly_score', target_rec['metrics'])
                self.assertEqual(target_rec['edge_ai']['source'], 'lokalny_ml')

    def test_isolation_forest_catches_never_seen_ood_anomaly(self):
        self.analyzer.reset_state()
        novel_payload = {
            'status': 'ok',
            'scenario_id': 'scenariusz_7',
            'generated_at': '2026-12-03T12:00:00+00:00',
            'data': [
                {
                    'device_id': 'wt_01_node',
                    'device_name': 'Turbina WT-01',
                    'timestamp': '2026-12-03T12:00:00+00:00',
                    'sequence_id': 1,
                    'metrics': {
                        'wind_speed_m_s': 10.5,
                        'rotor_rpm': 31.0,
                        'active_power_mw': 3.5,
                        'blade_pitch_deg': -16.0,
                        'blade_pitch_target_deg': 4.0,
                        'gearbox_oil_temp_c': 16.0,
                        'generator_winding_temp_c': 28.0,
                        'grid_breaker_status': 'CLOSED_SYNCHRONIZED',
                        'pitch_control_status': 'OK',
                        'cabinet_door_open': True,
                    },
                }
            ],
        }
        enriched = self.analyzer.analyze_payload(novel_payload)
        rec = enriched['data'][0]
        self.assertTrue(rec['is_anomaly'])
        self.assertTrue(rec['ml_analysis']['iforest_anomaly'])

    def test_new_substation_peer_attempt_parameter_detects_cyberattack(self):
        self.analyzer.reset_state()
        clock = [25.0]
        base_time = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
        sim = LocalTelemetryModel(
            clock=lambda: clock[0],
            utcnow=lambda: base_time + timedelta(seconds=clock[0]),
        )
        sim.started = 0.0
        result = None
        for step, attempts in enumerate((90, 110, 125)):
            clock[0] = 25.0 + step
            payload = sim.snapshot({'scenario': 'normal', 'device_id': 'substation_gw'})
            station = next(item for item in payload['data'] if item['device_id'] == 'substation_gw')
            station['metrics']['peer_connection_attempts_min'] = attempts
            result = self.analyzer.analyze_payload(payload)

        station = next(item for item in result['data'] if item['device_id'] == 'substation_gw')
        self.assertEqual(station['ml_analysis']['predicted_class'], 'cyberattack')
        self.assertTrue(station['ml_analysis']['is_anomaly'])

    def test_preserves_external_api_flag_while_providing_ml_comparison(self):
        self.analyzer.reset_state()
        payload = {
            'status': 'ok',
            'scenario_id': 'scenariusz_7',
            'generated_at': '2026-12-03T12:00:00+00:00',
            'data': [
                {
                    'device_id': 'wt_01_node',
                    'device_name': 'Turbina WT-01',
                    'timestamp': '2026-12-03T12:00:00+00:00',
                    'sequence_id': 1,
                    'is_anomaly': False,
                    'metrics': {
                        'wind_speed_m_s': 11.0,
                        'rotor_rpm': 0.0,
                        'active_power_mw': 0.0,
                        'blade_pitch_deg': 90.0,
                        'blade_pitch_target_deg': 90.0,
                        'gearbox_oil_temp_c': 61.0,
                        'generator_winding_temp_c': 55.0,
                        'grid_breaker_status': 'OPEN',
                        'pitch_control_status': 'SHUTDOWN',
                    },
                }
            ],
        }
        enriched = self.analyzer.analyze_payload(payload)
        rec = enriched['data'][0]
        # Zewnętrzna flaga API pozostaje nienaruszona, a ML zapisuje porównanie w ml_analysis.
        self.assertFalse(rec['is_anomaly'])
        self.assertFalse(rec['ml_analysis']['applied_to_record'])
        self.assertTrue(rec['ml_analysis']['is_anomaly'])
        self.assertEqual(rec['ml_analysis']['predicted_class'], 'grid_disconnect')

    def test_train_and_save_model_writes_loadable_artifact(self):
        with tempfile.TemporaryDirectory(prefix='eco-ml-') as tmp:
            out = Path(tmp) / 'model.json'
            trained = train_and_save_model(output_path=out, rf_trees=15, if_trees=25)
            self.assertTrue(out.is_file())
            loaded = HybridTelemetryAnalyzer.load(out)
            self.assertEqual(set(loaded.models), {FAMILY_TURBINE, FAMILY_SUBSTATION})
            self.assertEqual(loaded.metadata['rf_trees'], 15)
            self.assertEqual(trained.model_path, out)


class MLGuiIntegrationTests(unittest.TestCase):
    def tearDown(self):
        import gc
        gc.collect()

    def test_scada_gui_runs_ml_tab_updates_cards_and_logs_incidents(self):
        with tempfile.TemporaryDirectory(prefix='eco-ml-gui-') as directory:
            inc_manager = IncidentTelemetryManager(directory, window_seconds=300)
            with patch('app.IncidentTelemetryManager', return_value=inc_manager), \
                 patch('app.MeasurementHistoryManager', side_effect=lambda: MeasurementHistoryManager(Path(directory) / 'historia')), \
                 patch('app.load_archived_telemetry', return_value=[]), \
                 patch.object(EcoWindApp, 'api_request'), \
                 patch('app.zapisz_zdarzenie') as logger:
                window = EcoWindApp()
                window.withdraw()
                clock = [40.0]
                base_time = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
                sim = LocalTelemetryModel(
                    clock=lambda: clock[0],
                    utcnow=lambda: base_time + timedelta(seconds=clock[0]),
                )
                sim.started = 0.0

                def push(scenario, device_id='wt_01_node'):
                    clock[0] += 1.0
                    payload = sim.snapshot({'scenario': scenario, 'device_id': device_id})
                    window.api_results.put((payload, None))
                    window.after_cancel(window.api_poll_timer)
                    window.poll_api()
                    window.update_idletasks()

                try:
                    # Zakładka MQTT pozostaje ukryta; raport ML jest widoczny.
                    tab_states = {window.notebook.tab(tab, 'text'): window.notebook.tab(tab, 'state')
                                  for tab in window.notebook.tabs()}
                    self.assertEqual(tab_states['Analiza ML'], 'normal')
                    self.assertEqual(tab_states['Połączenie MQTT'], 'hidden')
                    self.assertEqual(tab_states['Telemetria API'], 'normal')

                    push('normal')
                    self.assertEqual(window.device_cards['wt_01_node'].device_status.get(), 'BEZ ANOMALII')
                    self.assertIn('Praca normalna', window.device_cards['wt_01_node'].ml_summary.get())

                    push('gearbox_overheat', 'wt_01_node')
                    self.assertEqual(window.device_cards['wt_01_node'].device_status.get(), 'ANOMALIA')
                    self.assertIn('Przegrzanie przekładni', window.device_cards['wt_01_node'].ml_summary.get())
                    self.assertIn('ALERT AWARIA', window.api_anomaly_summary.get())
                    self.assertIn('Przegrzanie przekładni', window.api_anomaly_summary.get())
                    self.assertIn('[Turbiny]', window.ml_panel.metrics_text.get('1.0', 'end'))
                    self.assertIn('16 cech', window.ml_panel.metrics_text.get('1.0', 'end'))
                    self.assertIn('próg RF=0.45', window.ml_panel.metrics_text.get('1.0', 'end'))
                    self.assertTrue(any('AWARIA ML' in window.ml_panel.pred_tree.item(item, 'values')
                                        for item in window.ml_panel.pred_tree.get_children()))
                    self.assertTrue(any(call.args[2] == 'wt_01_node' and call.args[3] == 'poczatek'
                                        for call in logger.call_args_list))
                    self.assertEqual(len(window.ml_panel.pred_tree.get_children()), 9)

                    window.update_api_anomaly_summary([{
                        'device_id': 'substation_gw',
                        'device_name': 'Stacja transformatorowa',
                        'is_anomaly': False,
                        'ml_analysis': {
                            'is_anomaly': True,
                            'predicted_class': 'cyberattack',
                            'predicted_label': 'Podejrzenie cyberataku (połączenia peer)',
                            'anomaly_score': 0.99,
                            'applied_to_record': False,
                        },
                    }])
                    self.assertIn('ALERT ATAK', window.api_anomaly_summary.get())
                    self.assertIn('porównanie ML; flaga API zachowana', window.api_anomaly_summary.get())
                    self.assertIn('Anomalie API: brak anomalii', window.api_anomaly_summary.get())

                    push('normal')
                    self.assertEqual(window.device_cards['wt_01_node'].device_status.get(), 'BEZ ANOMALII')
                    self.assertTrue(any(call.args[2] == 'wt_01_node' and call.args[3] == 'koniec'
                                        for call in logger.call_args_list))

                    window.close()
                    deadline = time.monotonic() + 5
                    while window.telemetry_worker.is_alive() and time.monotonic() < deadline:
                        window.update()
                        time.sleep(0.01)
                    window.update()
                    incident_files = list(Path(directory).glob('*.jsonl'))
                    self.assertEqual(len(incident_files), 1)
                finally:
                    if not window.closing:
                        window.close()
                    limit = time.monotonic() + 5
                    while window.telemetry_worker.is_alive() and time.monotonic() < limit:
                        time.sleep(0.01)


if __name__ == '__main__':
    unittest.main()
