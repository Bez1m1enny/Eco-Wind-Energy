"""Trening i walidacja hybrydowego modelu ML (Isolation Forest + Random Forest) dla Eco-Wind.

Skrypt łączy rzeczywiste i historyczne raporty z katalogu Raporty/Incydenty/
z kontrolowanymi epizodami czasowymi z LocalTelemetryModel, wykonuje warstwowy
podział train/test po całych epizodach (bez wycieku między treningiem a testem)
i zapisuje wytrenowany model do modele/eco_wind_ml_model.json.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import sys

from project_paths import PROJECT_ROOT, prepare_imports
prepare_imports()

from lokalny_model import DEVICES, INCIDENTS, LocalTelemetryModel, available_scenarios
from ml_algorithms import (
    IsolationForest,
    RandomForestClassifier,
    binary_anomaly_metrics,
    classification_metrics,
    stratified_group_split,
)
from ml_detector import DEFAULT_MODEL_PATH, HybridFamilyModel, HybridTelemetryAnalyzer
from ml_features import (
    FAMILY_SUBSTATION,
    FAMILY_TURBINE,
    SUBSTATION_FEATURES,
    TURBINE_FEATURES,
    TelemetryFeatureTracker,
    scenario_label,
)


TURBINE_MODE_MAP = {
    'normal': 'normal',
    'gearbox_resonance': 'gearbox_resonance',
    'simulated_gearbox_overheat': 'gearbox_overheat',
    'simulated_generator_overheat': 'generator_overheat',
    'simulated_pitch_fault': 'pitch_fault',
    'simulated_grid_disconnect': 'grid_disconnect',
    'simulated_turbine_failure': 'grid_disconnect',
    'simulated_telemetry_replay': 'telemetry_replay',
    'simulated_telemetry_spoof': 'telemetry_spoof',
    'simulated_telemetry_drop': 'telemetry_drop',
}

SUBSTATION_MODE_MAP = {
    'normal': 'normal',
    'simulated_substation_failure': 'failure',
    'simulated_communication_failure': 'communication_failure',
    'simulated_telemetry_replay': 'telemetry_replay',
    'simulated_telemetry_spoof': 'telemetry_spoof',
    'simulated_telemetry_drop': 'telemetry_drop',
    'simulated_cyberattack': 'cyberattack',
}


def _collect_incident_samples(directory=INCIDENTS):
    """Wczytaj etykietowane próbki z istniejących raportów incydentów (bez wycieku cech)."""
    datasets = {
        FAMILY_TURBINE: {'X': [], 'y': [], 'groups': [], 'sources': Counter()},
        FAMILY_SUBSTATION: {'X': [], 'y': [], 'groups': [], 'sources': Counter()},
    }
    directory = Path(directory)
    if not directory.is_dir():
        return datasets

    for path in sorted(directory.glob('*.jsonl')):
        if path.name == 'incydenty.jsonl':
            continue
        tracker = TelemetryFeatureTracker()
        file_stem = path.stem
        try:
            lines = path.read_text(encoding='utf-8-sig').splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get('typ') != 'TELEMETRIA':
                continue
            payload = item.get('odpowiedz_api')
            if not isinstance(payload, dict):
                continue
            records = payload.get('data', [])
            if isinstance(records, dict):
                records = [records]
            if not isinstance(records, list):
                continue
            extracted = tracker.extract_snapshot(records)
            for record, family, vector in extracted:
                if family is None or vector is None:
                    continue
                mode = record.get('operation_mode')
                flag = record.get('is_anomaly')
                if family == FAMILY_TURBINE:
                    label = TURBINE_MODE_MAP.get(mode)
                    repeat_streak = vector[TURBINE_FEATURES.index('repeat_streak')]
                else:
                    label = SUBSTATION_MODE_MAP.get(mode)
                    repeat_streak = vector[SUBSTATION_FEATURES.index('repeat_streak')]
                if label is None:
                    continue
                if label == 'normal' and (flag is not False or repeat_streak > 0):
                    # Pomijamy starsze statyczne ramki sprzed dodania naturalnej zmienności.
                    continue
                if label == 'telemetry_replay' and repeat_streak < 2:
                    continue
                group_id = f'file:{file_stem}:{record.get("device_id")}:{label}'
                ds = datasets[family]
                ds['X'].append(vector)
                ds['y'].append(label)
                ds['groups'].append(group_id)
                ds['sources']['raporty_incydenty'] += 1
    return datasets


def _jitter_record(record, family, rng):
    """Dodaj delikatny szum pomiarowy, aby model generalizował poza sztywne wzorce."""
    copy_rec = deepcopy(record)
    metrics = copy_rec.get('metrics', {})
    if family == FAMILY_TURBINE:
        for key, sigma, digits, lo in (
            ('wind_speed_m_s', 0.25, 2, 0.0),
            ('rotor_rpm', 0.12, 2, 0.0),
            ('active_power_mw', 0.06, 3, 0.0),
            ('gearbox_oil_temp_c', 0.45, 1, 10.0),
            ('generator_winding_temp_c', 0.65, 1, 20.0),
        ):
            val = metrics.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0.0:
                metrics[key] = round(max(lo, val + rng.gauss(0.0, sigma)), digits)
    elif family == FAMILY_SUBSTATION:
        for key, sigma, digits, lo in (
            ('total_farm_power_mw', 1.2, 3, 0.0),
            ('radio_link_utilization_kbps', 0.5, 2, 0.0),
        ):
            val = metrics.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0.0:
                metrics[key] = round(max(lo, val + rng.gauss(0.0, sigma)), digits)
    return copy_rec


def _collect_simulator_samples(seed=42):
    """Wygeneruj wieloepizodowe przebiegi czasowe ze wszystkich scenariuszy LocalTelemetryModel."""
    rng = random.Random(seed)
    datasets = {
        FAMILY_TURBINE: {'X': [], 'y': [], 'groups': [], 'sources': Counter()},
        FAMILY_SUBSTATION: {'X': [], 'y': [], 'groups': [], 'sources': Counter()},
    }
    base_time = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

    # Próbki reprezentują różne fazy pracy turbin o wspólnym schemacie.
    for target in ('substation_gw', 'wt_01_node', 'wt_04_node', 'wt_09_node',
                   'wt_18_node', 'wt_33_node', 'wt_40_node'):
        target_family = FAMILY_SUBSTATION if target == 'substation_gw' else FAMILY_TURBINE
        for scenario in available_scenarios(target):
            episodes = 8 if scenario == 'normal' else 6
            steps_per_ep = 36 if scenario == 'normal' else 20
            for ep in range(episodes):
                start_offset = ep * 73 + rng.randint(0, 35)
                clock = [float(start_offset)]
                model = LocalTelemetryModel(
                    clock=lambda c=clock: c[0],
                    utcnow=lambda c=clock: base_time + timedelta(seconds=c[0]),
                )
                model.started = 0.0
                tracker = TelemetryFeatureTracker()
                group_id = f'sim:{target}:{scenario}:ep{ep}'
                # Normalna praca obejmuje także oryginalnie gładkie przebiegi;
                # inaczej krótki zastój wartości bywa mylony z odtwarzaniem danych.
                apply_jitter = scenario != 'telemetry_replay' and not (scenario == 'normal' and ep % 2 == 0)

                # W epizodach replay najpierw rozgrzewamy bufor 3 krokami normalnymi.
                warmup = 3 if scenario == 'telemetry_replay' else 0
                for step in range(warmup + steps_per_ep):
                    clock[0] = float(start_offset + step)
                    active_scenario = 'normal' if step < warmup else scenario
                    payload = model.snapshot({'scenario': active_scenario, 'device_id': target})
                    records = payload['data']
                    if apply_jitter:
                        records = [
                            _jitter_record(rec, FAMILY_SUBSTATION if rec['device_id'] == 'substation_gw' else FAMILY_TURBINE, rng)
                            for rec in records
                        ]
                    extracted = tracker.extract_snapshot(records)
                    for rec, fam, vec in extracted:
                        if rec['device_id'] != target or fam != target_family or vec is None:
                            continue
                        if step < warmup:
                            continue
                        if scenario == 'telemetry_replay':
                            streak_idx = (TURBINE_FEATURES if fam == FAMILY_TURBINE else SUBSTATION_FEATURES).index('repeat_streak')
                            if vec[streak_idx] < 2:
                                continue
                        ds = datasets[fam]
                        ds['X'].append(vec)
                        ds['y'].append(scenario)
                        ds['groups'].append(group_id)
                        ds['sources']['symulator_lokalny'] += 1

    # Dodatkowe epizody cyberataku na stację transformatorową (wysokie peer_connection_attempts_min).
    for ep in range(6):
        start_offset = 400 + ep * 41
        clock = [float(start_offset)]
        model = LocalTelemetryModel(
            clock=lambda c=clock: c[0],
            utcnow=lambda c=clock: base_time + timedelta(seconds=c[0]),
        )
        model.started = 0.0
        tracker = TelemetryFeatureTracker()
        group_id = f'sim:substation_gw:cyberattack:ep{ep}'
        for step in range(18):
            clock[0] = float(start_offset + step)
            payload = model.snapshot({'scenario': 'normal', 'device_id': 'substation_gw'})
            records = payload['data']
            for rec in records:
                if rec['device_id'] == 'substation_gw':
                    rec['metrics']['peer_connection_attempts_min'] = rng.randint(45, 160)
            extracted = tracker.extract_snapshot(records)
            for rec, fam, vec in extracted:
                if rec['device_id'] == 'substation_gw' and fam == FAMILY_SUBSTATION and vec is not None:
                    ds = datasets[FAMILY_SUBSTATION]
                    ds['X'].append(vec)
                    ds['y'].append('cyberattack')
                    ds['groups'].append(group_id)
                    ds['sources']['symulator_lokalny'] += 1

    return datasets


def _generate_unseen_ood_samples(family, seed=99):
    """Wygeneruj syntetyczne, NIGDY niepokazywane podczas treningu anomalie OOD do testu Isolation Forest."""
    rng = random.Random(seed)
    samples = []
    if family == FAMILY_TURBINE:
        # 1) Nadmierne obroty wirnika przy normalnym wietrze + nietypowo zimny olej
        for _ in range(25):
            wind = rng.uniform(9.5, 12.5)
            rpm = rng.uniform(25.0, 32.0)
            power = rng.uniform(3.2, 4.2)
            pitch = rng.uniform(-18.0, -8.0)
            oil = rng.uniform(15.0, 28.0)
            gen = rng.uniform(25.0, 35.0)
            samples.append([
                wind, rpm, power, pitch, oil, gen,
                abs(pitch - 4.0), power / wind, rpm / wind, gen - (55.0 + 3.0 * power),
                0.0, 0.0, 0.0, 1.0, 0.0, rng.uniform(3.5, 7.0),
            ])
        # 2) Otwarte drzwi szafy + skok temperatury łożyska/oleju + gwałtowne drganie mocy
        for _ in range(25):
            wind = rng.uniform(6.0, 9.0)
            rpm = rng.uniform(18.0, 23.0)
            power = rng.uniform(5.2, 6.8)
            pitch = rng.uniform(45.0, 60.0)
            oil = rng.uniform(118.0, 138.0)
            gen = rng.uniform(135.0, 155.0)
            samples.append([
                wind, rpm, power, pitch, oil, gen,
                abs(pitch - 5.0), power / wind, rpm / wind, gen - (55.0 + 3.0 * power),
                0.0, 0.0, 0.0, 1.0, 0.0, rng.uniform(5.0, 10.0),
            ])
    else:
        # Stacja: niemożliwy skok mocy farmy + przeciążenie łącza radiowego
        for _ in range(25):
            power = rng.uniform(220.0, 290.0)
            online = float(rng.randint(12, 24))
            radio = rng.uniform(120.0, 220.0)
            peers = float(rng.randint(8, 20))
            samples.append([
                power, online, radio, peers,
                power / max(online, 1.0), rng.uniform(1.8, 2.6),
                0.0, 0.0, 0.0, 0.0, rng.uniform(6.0, 14.0),
            ])
        # Stacja: niepełna liczba turbin przy dziwnie niskim łączu i zerowych błędach
        for _ in range(25):
            power = rng.uniform(15.0, 35.0)
            online = float(rng.randint(5, 14))
            radio = rng.uniform(75.0, 110.0)
            peers = float(rng.randint(15, 28))
            samples.append([
                power, online, radio, peers,
                power / max(online, 1.0), rng.uniform(0.15, 0.35),
                0.0, 0.0, 0.0, 0.0, rng.uniform(4.0, 9.0),
            ])
    return samples


def _merge_datasets(first, second):
    merged = {}
    for family in (FAMILY_TURBINE, FAMILY_SUBSTATION):
        merged[family] = {
            'X': first[family]['X'] + second[family]['X'],
            'y': first[family]['y'] + second[family]['y'],
            'groups': first[family]['groups'] + second[family]['groups'],
            'sources': first[family]['sources'] + second[family]['sources'],
        }
    return merged


def train_hybrid_models(*, incidents_dir=INCIDENTS, random_state=42,
                        rf_trees=60, if_trees=100):
    """Wytrenuj i zwaliduj hybrydowe modele dla turbin oraz stacji transformatorowej."""
    inc_data = _collect_incident_samples(incidents_dir)
    sim_data = _collect_simulator_samples(seed=random_state)
    combined = _merge_datasets(inc_data, sim_data)

    family_configs = (
        (FAMILY_TURBINE, TURBINE_FEATURES),
        (FAMILY_SUBSTATION, SUBSTATION_FEATURES),
    )

    models = {}
    overall_summary = {}
    for offset, (family, feature_names) in enumerate(family_configs):
        ds = combined[family]
        X, y, groups = ds['X'], ds['y'], ds['groups']
        train_idx, test_idx = stratified_group_split(X, y, groups, test_size=0.25, random_state=random_state + offset)

        X_train = [X[i] for i in train_idx]
        y_train = [y[i] for i in train_idx]
        X_test = [X[i] for i in test_idx]
        y_test = [y[i] for i in test_idx]

        # 1) Isolation Forest uczony wyłącznie na normalnych próbkach ze zbioru treningowego.
        normal_train = [row for row, label in zip(X_train, y_train) if label == 'normal']
        normal_test = [row for row, label in zip(X_test, y_test) if label == 'normal']
        split_cal = max(1, int(len(normal_train) * 0.8))
        if_train = normal_train[:split_cal]
        if_cal = normal_train[split_cal:] if split_cal < len(normal_train) else normal_train

        iforest = IsolationForest(
            n_estimators=if_trees,
            max_samples=min(256, len(if_train)),
            contamination=0.01,
            random_state=random_state + offset * 17,
        ).fit(if_train, calibration_X=if_cal)

        # 2) Random Forest uczony wieloklasowo na zbiorze treningowym.
        rforest = RandomForestClassifier(
            n_estimators=rf_trees,
            max_depth=12,
            min_samples_leaf=2,
            max_thresholds=24,
            class_weight='balanced',
            random_state=random_state + offset * 31,
        ).fit(X_train, y_train)

        hybrid = HybridFamilyModel(
            family=family,
            feature_names=feature_names,
            isolation_forest=iforest,
            random_forest=rforest,
            rf_threshold=0.45,
        )

        # 3) Walidacja na wydzielonym zbiorze testowym.
        test_preds = [hybrid.predict(row) for row in X_test]
        y_pred_cls = [pred['predicted_class'] for pred in test_preds]
        y_true_anom = [label != 'normal' for label in y_test]
        y_pred_anom = [pred['is_anomaly'] for pred in test_preds]

        cls_metrics = classification_metrics(y_test, y_pred_cls)
        bin_metrics = binary_anomaly_metrics(y_true_anom, y_pred_anom)

        # 4) Test samego Isolation Forest na normalnych danych testowych i nieznanych anomaliach OOD.
        ood_samples = _generate_unseen_ood_samples(family, seed=random_state + 500 + offset)
        ood_detected = sum(1 for row in ood_samples if iforest.predict_anomaly(row)[0])
        if_normal_fp = sum(1 for row in normal_test if iforest.predict_anomaly(row)[0])
        if_test_anom_rows = [row for row, label in zip(X_test, y_test) if label != 'normal']
        if_known_anom_det = sum(1 for row in if_test_anom_rows if iforest.predict_anomaly(row)[0])

        ranked_features = sorted(
            zip(feature_names, rforest.feature_importances),
            key=lambda item: item[1],
            reverse=True,
        )

        family_meta = {
            'train_samples': len(X_train),
            'test_samples': len(X_test),
            'normal_train_samples': len(normal_train),
            'data_sources': dict(ds['sources']),
            'class_distribution_train': dict(sorted(Counter(y_train).items())),
            'class_distribution_test': dict(sorted(Counter(y_test).items())),
            'classification_metrics': cls_metrics,
            'binary_anomaly_metrics': bin_metrics,
            'isolation_forest_metrics': {
                'threshold': iforest.threshold,
                'normal_test_fpr': round(if_normal_fp / len(normal_test), 4) if normal_test else 0.0,
                'known_anomaly_recall': round(if_known_anom_det / len(if_test_anom_rows), 4) if if_test_anom_rows else 0.0,
                'unseen_ood_recall': round(ood_detected / len(ood_samples), 4) if ood_samples else 0.0,
                'unseen_ood_samples': len(ood_samples),
            },
            'top_features': [
                {'feature': name, 'importance': round(float(score), 4)}
                for name, score in ranked_features[:8]
            ],
        }
        hybrid.metadata = family_meta
        models[family] = hybrid
        overall_summary[family] = family_meta

    metadata = {
        'trained_at_utc': datetime.now(timezone.utc).isoformat(),
        'engine': 'pure_python_hybrid_iforest_rforest',
        'random_state': random_state,
        'rf_trees': rf_trees,
        'if_trees': if_trees,
        'summary': {
            family: {
                'accuracy': meta['classification_metrics']['accuracy'],
                'macro_f1': meta['classification_metrics']['macro_f1'],
                'binary_f1': meta['binary_anomaly_metrics']['f1'],
                'binary_fpr': meta['binary_anomaly_metrics']['fpr'],
                'ood_recall': meta['isolation_forest_metrics']['unseen_ood_recall'],
                'train_samples': meta['train_samples'],
                'test_samples': meta['test_samples'],
            }
            for family, meta in overall_summary.items()
        },
    }
    return HybridTelemetryAnalyzer(models=models, metadata=metadata)


def train_and_save_model(output_path=DEFAULT_MODEL_PATH, **kwargs):
    analyzer = train_hybrid_models(**kwargs)
    analyzer.save(output_path)
    return analyzer


def format_training_report(analyzer):
    lines = ['=== Raport treningu hybrydowego modelu ML Eco-Wind ===']
    lines.append(f'Plik modelu: {analyzer.model_path}')
    lines.append(f'Czas treningu (UTC): {analyzer.metadata.get("trained_at_utc", "—")}')
    for family, model in analyzer.models.items():
        meta = model.metadata
        cls_m = meta['classification_metrics']
        bin_m = meta['binary_anomaly_metrics']
        if_m = meta['isolation_forest_metrics']
        title = 'Turbiny' if family == FAMILY_TURBINE else 'Stacja transformatorowa'
        lines.append('')
        lines.append(f'--- {title} ---')
        lines.append(f'  Próbki train / test: {meta["train_samples"]} / {meta["test_samples"]} (źródła: {meta["data_sources"]})')
        lines.append(f'  Wieloklasowe: Accuracy = {cls_m["accuracy"]:.2%}, Macro F1 = {cls_m["macro_f1"]:.2%}')
        lines.append(f'  Detekcja anomalii: Precision = {bin_m["precision"]:.2%}, Recall = {bin_m["recall"]:.2%}, F1 = {bin_m["f1"]:.2%}, FPR = {bin_m["fpr"]:.2%}')
        lines.append(f'  Isolation Forest (OOD): próg = {if_m["threshold"]:.4f}, recall nieznanych OOD = {if_m["unseen_ood_recall"]:.2%}, FPR na normalnych = {if_m["normal_test_fpr"]:.2%}')
        lines.append('  Metryki per klasa:')
        for cls_name, stats in cls_m['per_class'].items():
            if stats['support'] == 0 and stats['f1'] == 0:
                continue
            lines.append(f'    - {cls_name} ({scenario_label(cls_name)}): P={stats["precision"]:.2%} R={stats["recall"]:.2%} F1={stats["f1"]:.2%} (n={stats["support"]})')
    return '\n'.join(lines)


def main(argv=None):
    target = Path(argv[1]) if argv and len(argv) > 1 else DEFAULT_MODEL_PATH
    analyzer = train_and_save_model(output_path=target)
    print(format_training_report(analyzer))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
