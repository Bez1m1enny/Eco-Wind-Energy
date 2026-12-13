"""Niezależny hybrydowy analizator ML (Isolation Forest + Random Forest) dla Eco-Wind."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import threading

from ml_algorithms import IsolationForest, RandomForestClassifier
from ml_features import (
    FAMILY_SUBSTATION,
    FAMILY_TURBINE,
    TelemetryFeatureTracker,
    scenario_label,
)
from project_paths import PROJECT_ROOT


MODEL_DIR = PROJECT_ROOT / 'modele'
DEFAULT_MODEL_PATH = MODEL_DIR / 'eco_wind_ml_model.json'


class HybridFamilyModel:
    """Para modeli (nienadzorowany Isolation Forest + nadzorowany Random Forest) dla rodziny urządzeń."""

    def __init__(self, family, feature_names, isolation_forest, random_forest,
                 rf_threshold=0.45, metadata=None):
        self.family = family
        self.feature_names = list(feature_names)
        self.isolation_forest = isolation_forest
        self.random_forest = random_forest
        self.rf_threshold = float(rf_threshold)
        self.metadata = dict(metadata or {})

    def predict(self, vector):
        probs = self.random_forest.predict_proba(vector)
        rf_class, rf_conf = max(probs.items(), key=lambda item: (item[1], item[0]))
        normal_prob = probs.get('normal', 0.0)
        rf_anom_prob = max(0.0, min(1.0, 1.0 - normal_prob))

        if_anom, if_raw = self.isolation_forest.predict_anomaly(vector)
        if_cal = self.isolation_forest.calibrated_score(if_raw)

        rf_flags_anomaly = (rf_class != 'normal') and (rf_anom_prob >= self.rf_threshold)
        if rf_flags_anomaly:
            is_anomaly = True
            predicted_class = rf_class
            detector = 'hybrid' if if_anom else 'random_forest'
            confidence = rf_conf
        elif if_anom:
            is_anomaly = True
            predicted_class = 'unknown_anomaly'
            detector = 'isolation_forest'
            confidence = if_cal
        else:
            is_anomaly = False
            predicted_class = 'normal'
            detector = 'hybrid'
            confidence = normal_prob

        combined_score = max(rf_anom_prob, if_cal) if is_anomaly else min(0.49, max(rf_anom_prob, if_cal * 0.7))
        top_probs = sorted(probs.items(), key=lambda item: item[1], reverse=True)[:3]

        return {
            'family': self.family,
            'is_anomaly': bool(is_anomaly),
            'predicted_class': predicted_class,
            'predicted_label': scenario_label(predicted_class),
            'anomaly_score': round(float(combined_score), 3),
            'confidence': round(float(confidence), 3),
            'rf_class': rf_class,
            'rf_confidence': round(float(rf_conf), 3),
            'rf_anomaly_prob': round(float(rf_anom_prob), 3),
            'iforest_score': round(float(if_raw), 4),
            'iforest_threshold': round(float(self.isolation_forest.threshold), 4),
            'iforest_calibrated': round(float(if_cal), 3),
            'iforest_anomaly': bool(if_anom),
            'detector': detector,
            'top_probabilities': [
                {'class': cls_name, 'label': scenario_label(cls_name), 'probability': round(float(prob), 3)}
                for cls_name, prob in top_probs
            ],
        }

    def to_dict(self):
        return {
            'family': self.family,
            'feature_names': self.feature_names,
            'rf_threshold': self.rf_threshold,
            'isolation_forest': self.isolation_forest.to_dict(),
            'random_forest': self.random_forest.to_dict(),
            'metadata': self.metadata,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            family=data['family'],
            feature_names=data['feature_names'],
            isolation_forest=IsolationForest.from_dict(data['isolation_forest']),
            random_forest=RandomForestClassifier.from_dict(data['random_forest']),
            rf_threshold=data.get('rf_threshold', 0.45),
            metadata=data.get('metadata', {}),
        )


class HybridTelemetryAnalyzer:
    """Niezależny analizator telemetrii SCADA uruchamiany po odbiorze danych z MQTT."""

    def __init__(self, models, metadata=None, model_path=None):
        self.models = dict(models)
        self.metadata = dict(metadata or {})
        self.model_path = Path(model_path) if model_path is not None else None
        self.tracker = TelemetryFeatureTracker()
        self._lock = threading.Lock()
        self.total_evaluated = 0
        self.total_anomalies = 0
        self.latest_predictions = {}
        self.recent_detections = deque(maxlen=60)
        self._last_device_class = {}

    @property
    def is_loaded(self):
        return bool(self.models)

    def reset_state(self):
        """Wyczyść bufor czasowy cech (np. po zmianie źródła API)."""
        with self._lock:
            self.tracker.reset()
            self.latest_predictions.clear()
            self._last_device_class.clear()

    def analyze_payload(self, payload, *, overwrite_existing=False):
        """Zwróć kopię odpowiedzi wzbogaconą o analizę ML bez modyfikowania wejścia."""
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
            return payload
        with self._lock:
            copied = deepcopy(payload)
            records = copied['data']
            extracted = self.tracker.extract_snapshot(records)
            evaluated_at = datetime.now(timezone.utc).isoformat()
            for record, family, vector in extracted:
                if family is None or family not in self.models or vector is None:
                    continue
                prediction = self.models[family].predict(vector)
                device_id = str(record.get('device_id') or family)
                has_source_flag = type(record.get('is_anomaly')) is bool
                applied_flag = (not has_source_flag) or overwrite_existing
                prediction['device_id'] = device_id
                prediction['device_name'] = str(record.get('device_name') or device_id)
                prediction['timestamp'] = record.get('timestamp') or evaluated_at
                prediction['evaluated_at'] = evaluated_at
                prediction['applied_to_record'] = applied_flag
                prediction['source_is_anomaly'] = record.get('is_anomaly') if has_source_flag else None

                record['ml_analysis'] = prediction
                if applied_flag:
                    record['is_anomaly'] = prediction['is_anomaly']
                    metrics = record.setdefault('metrics', {})
                    if isinstance(metrics, dict):
                        metrics['ml_anomaly_score'] = prediction['anomaly_score']
                    record['edge_ai'] = {
                        'anomaly_score': prediction['anomaly_score'],
                        'predicted_class': prediction['predicted_class'],
                        'predicted_label': prediction['predicted_label'],
                        'confidence': prediction['confidence'],
                        'iforest_score': prediction['iforest_score'],
                        'iforest_anomaly': prediction['iforest_anomaly'],
                        'detector': prediction['detector'],
                        'source': 'lokalny_ml',
                    }

                self.total_evaluated += 1
                if prediction['is_anomaly']:
                    self.total_anomalies += 1
                self.latest_predictions[device_id] = prediction

                prev_cls = self._last_device_class.get(device_id)
                cur_cls = prediction['predicted_class']
                if prev_cls != cur_cls and (cur_cls != 'normal' or prev_cls is not None):
                    self.recent_detections.appendleft({
                        'time': evaluated_at,
                        'device_id': device_id,
                        'predicted_class': cur_cls,
                        'predicted_label': prediction['predicted_label'],
                        'is_anomaly': prediction['is_anomaly'],
                        'anomaly_score': prediction['anomaly_score'],
                        'detector': prediction['detector'],
                    })
                self._last_device_class[device_id] = cur_cls
            return copied

    def snapshot_status(self):
        """Zwróć bezpieczną migawkę stanu i ostatnich predykcji dla interfejsu GUI."""
        with self._lock:
            return {
                'loaded': self.is_loaded,
                'model_path': str(self.model_path) if self.model_path else '',
                'metadata': deepcopy(self.metadata),
                'total_evaluated': self.total_evaluated,
                'total_anomalies': self.total_anomalies,
                'latest_predictions': deepcopy(self.latest_predictions),
                'recent_detections': list(self.recent_detections),
                'families': {
                    family: {
                        'feature_names': list(model.feature_names),
                        'classes': list(model.random_forest.classes),
                        'rf_trees': len(model.random_forest.trees),
                        'rf_threshold': model.rf_threshold,
                        'if_trees': len(model.isolation_forest.trees),
                        'if_threshold': model.isolation_forest.threshold,
                        'feature_importances': list(model.random_forest.feature_importances),
                        'metadata': deepcopy(model.metadata),
                    }
                    for family, model in self.models.items()
                },
            }

    def save(self, path=DEFAULT_MODEL_PATH):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            'format_version': 1,
            'architecture': 'hybrid_isolation_forest_random_forest',
            'metadata': self.metadata,
            'models': {family: model.to_dict() for family, model in self.models.items()},
        }
        tmp = target.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
            tmp.replace(target)
        finally:
            if tmp.exists():
                tmp.unlink()
        self.model_path = target
        return target

    @classmethod
    def load(cls, path=DEFAULT_MODEL_PATH):
        source = Path(path)
        raw = json.loads(source.read_text(encoding='utf-8'))
        if not isinstance(raw, dict) or raw.get('format_version') != 1 or not isinstance(raw.get('models'), dict):
            raise ValueError('Nieprawidłowy format pliku modelu ML.')
        models = {}
        for family in (FAMILY_TURBINE, FAMILY_SUBSTATION):
            if family in raw['models']:
                models[family] = HybridFamilyModel.from_dict(raw['models'][family])
        if not models:
            raise ValueError('Plik modelu ML nie zawiera wytrenowanych modeli urządzeń.')
        return cls(models=models, metadata=raw.get('metadata', {}), model_path=source)

    @classmethod
    def load_default(cls):
        if not DEFAULT_MODEL_PATH.is_file():
            return None
        try:
            return cls.load(DEFAULT_MODEL_PATH)
        except (OSError, ValueError, KeyError, TypeError):
            return None
