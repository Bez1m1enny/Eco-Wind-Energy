"""Algorytmy uczenia maszynowego w czystym Pythonie: Isolation Forest i Random Forest.

Implementacja nie wymaga zewnętrznych bibliotek ML i serializuje wytrenowane
modele do przenośnego formatu JSON.
"""
from collections import Counter
import math
import random


_EULER_GAMMA = 0.5772156649015329


def _average_path_length(n):
    """Średnia długość ścieżki nieudanego wyszukiwania w BST (Liu et al., 2008)."""
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    return 2.0 * (math.log(n - 1) + _EULER_GAMMA) - (2.0 * (n - 1) / n)


def _quantile(sorted_values, q):
    """Liniowa interpolacja kwantyla na posortowanej liście liczb."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = max(0.0, min(1.0, float(q))) * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    weight = pos - lo
    return float(sorted_values[lo]) * (1.0 - weight) + float(sorted_values[hi]) * weight


def _clean_vector(vector, expected_dim=None):
    values = []
    for item in vector:
        try:
            val = float(item)
        except (TypeError, ValueError):
            val = 0.0
        if not math.isfinite(val):
            val = 0.0
        values.append(val)
    if expected_dim is not None and len(values) != expected_dim:
        raise ValueError(f'Oczekiwano wektora cech o długości {expected_dim}, otrzymano {len(values)}.')
    return values


class IsolationForest:
    """Nienadzorowany detektor anomalii Isolation Forest (Liu et al., 2008).

    Uczony wyłącznie na próbkach pracy normalnej. Wykrywa zarówno znane, jak i
    wcześniej niewidziane odchylenia poza rozkładem (OOD).
    """

    def __init__(self, n_estimators=100, max_samples=256, contamination=0.01, random_state=42):
        self.n_estimators = int(n_estimators)
        self.max_samples = int(max_samples)
        self.contamination = float(contamination)
        self.random_state = int(random_state)
        self.trees = []
        self.sample_size = 0
        self.n_features = 0
        self.threshold = 0.62
        self.score_median = 0.42
        self.score_p95 = 0.52
        self.feature_bounds = []

    def _build_tree(self, rows, depth, height_limit, rng):
        n = len(rows)
        if depth >= height_limit or n <= 1:
            return {'s': n}
        n_features = len(rows[0])
        candidates = list(range(n_features))
        rng.shuffle(candidates)
        for feat in candidates:
            col = [row[feat] for row in rows]
            lo, hi = min(col), max(col)
            if hi - lo <= 1e-12:
                continue
            split = rng.uniform(lo, hi)
            left = [row for row in rows if row[feat] < split]
            right = [row for row in rows if row[feat] >= split]
            if not left or not right:
                continue
            return {
                'f': feat,
                't': round(split, 6),
                'l': self._build_tree(left, depth + 1, height_limit, rng),
                'r': self._build_tree(right, depth + 1, height_limit, rng),
            }
        return {'s': n}

    @staticmethod
    def _path_length(node, x, depth=0):
        while 'f' in node:
            node = node['l'] if x[node['f']] < node['t'] else node['r']
            depth += 1
        return depth + _average_path_length(node['s'])

    def fit(self, X, calibration_X=None):
        """Wytrenuj las drzew izolujących na próbkach normalnych."""
        if not X:
            raise ValueError('IsolationForest wymaga niepustego zbioru próbek normalnych.')
        clean_X = [_clean_vector(row) for row in X]
        self.n_features = len(clean_X[0])
        n = len(clean_X)
        self.sample_size = min(self.max_samples, n)
        height_limit = max(1, int(math.ceil(math.log2(max(2, self.sample_size)))))
        rng = random.Random(self.random_state)
        self.feature_bounds = []
        for feat in range(self.n_features):
            col = [row[feat] for row in clean_X]
            lo, hi = min(col), max(col)
            mean = sum(col) / n
            var = sum((v - mean) ** 2 for v in col) / max(1, n)
            std = math.sqrt(var)
            scale = max(std, (hi - lo) * 0.25, 0.25)
            self.feature_bounds.append([round(lo, 6), round(hi, 6), round(scale, 6)])
        self.trees = []
        for _ in range(self.n_estimators):
            if n > self.sample_size:
                indices = rng.sample(range(n), self.sample_size)
            else:
                indices = [rng.randrange(n) for _ in range(self.sample_size)]
            subset = [clean_X[idx] for idx in indices]
            self.trees.append(self._build_tree(subset, 0, height_limit, rng))
        cal_rows = [_clean_vector(row, self.n_features) for row in (calibration_X if calibration_X else clean_X)]
        scores = sorted(self.score(row) for row in cal_rows)
        self.score_median = round(_quantile(scores, 0.50), 4)
        self.score_p95 = round(_quantile(scores, 0.95), 4)
        q_level = max(0.90, min(0.999, 1.0 - self.contamination))
        # Drobny margines nad górnym kwantylem normalnych wyników ogranicza fałszywe alarmy.
        raw_thresh = _quantile(scores, q_level)
        spread = max(0.025, _quantile(scores, 0.99) - self.score_median)
        self.threshold = round(min(0.85, max(0.58, raw_thresh + 0.18 * spread)), 4)
        return self

    def _envelope_excess(self, vec):
        if not self.feature_bounds:
            return 0.0
        max_excess = 0.0
        for val, (lo, hi, scale) in zip(vec, self.feature_bounds):
            if val < lo:
                excess = (lo - val) / scale
            elif val > hi:
                excess = (val - hi) / scale
            else:
                excess = 0.0
            if excess > max_excess:
                max_excess = excess
        return max_excess

    def score(self, x):
        """Zwróć znormalizowany wynik anomalii w przedziale (0, 1)."""
        if not self.trees:
            raise RuntimeError('IsolationForest nie został wytrenowany.')
        vec = _clean_vector(x, self.n_features)
        c_n = _average_path_length(self.sample_size)
        if c_n <= 0.0:
            return 0.5
        avg_path = sum(self._path_length(tree, vec) for tree in self.trees) / len(self.trees)
        tree_score = float(2.0 ** (-avg_path / c_n))
        excess = self._envelope_excess(vec)
        if excess > 2.5:
            # Płynna korekta dla skrajnych odchyleń OOD poza obwiednią pracy normalnej.
            oob = 1.0 - math.exp(-0.22 * (excess - 2.5))
            return min(0.999, tree_score + (1.0 - tree_score) * oob)
        return tree_score

    def calibrated_score(self, raw_score):
        """Przelicz surowy wynik Isolation Forest na skalę [0, 1] względem progu."""
        if raw_score <= self.score_median:
            return 0.0
        if raw_score >= self.threshold:
            span = max(0.05, 1.0 - self.threshold)
            return min(1.0, 0.65 + 0.35 * ((raw_score - self.threshold) / span))
        span = max(0.05, self.threshold - self.score_median)
        return max(0.0, min(0.64, 0.64 * ((raw_score - self.score_median) / span)))

    def predict_anomaly(self, x):
        raw = self.score(x)
        return raw >= self.threshold, raw

    def to_dict(self):
        return {
            'n_estimators': self.n_estimators,
            'max_samples': self.max_samples,
            'contamination': self.contamination,
            'random_state': self.random_state,
            'sample_size': self.sample_size,
            'n_features': self.n_features,
            'threshold': self.threshold,
            'score_median': self.score_median,
            'score_p95': self.score_p95,
            'feature_bounds': self.feature_bounds,
            'trees': self.trees,
        }

    @classmethod
    def from_dict(cls, data):
        obj = cls(
            n_estimators=data['n_estimators'],
            max_samples=data['max_samples'],
            contamination=data.get('contamination', 0.01),
            random_state=data.get('random_state', 42),
        )
        obj.sample_size = int(data['sample_size'])
        obj.n_features = int(data['n_features'])
        obj.threshold = float(data['threshold'])
        obj.score_median = float(data.get('score_median', 0.42))
        obj.score_p95 = float(data.get('score_p95', 0.52))
        obj.feature_bounds = list(data.get('feature_bounds', []))
        obj.trees = data['trees']
        return obj


class RandomForestClassifier:
    """Nadzorowany klasyfikator wieloklasowy Random Forest (CART + Gini)."""

    def __init__(self, n_estimators=60, max_depth=12, min_samples_leaf=2,
                 max_thresholds=24, class_weight='balanced', random_state=42):
        self.n_estimators = int(n_estimators)
        self.max_depth = int(max_depth)
        self.min_samples_leaf = int(min_samples_leaf)
        self.max_thresholds = int(max_thresholds)
        self.class_weight = class_weight
        self.random_state = int(random_state)
        self.classes = []
        self.n_features = 0
        self.trees = []
        self.feature_importances = []

    @staticmethod
    def _gini_from_weights(counts, total):
        if total <= 0.0:
            return 0.0
        inv = 1.0 / total
        return 1.0 - sum((c * inv) ** 2 for c in counts)

    def _candidate_thresholds(self, values):
        uniq = sorted(set(values))
        if len(uniq) <= 1:
            return []
        if len(uniq) <= self.max_thresholds + 1:
            return [(uniq[i] + uniq[i + 1]) * 0.5 for i in range(len(uniq) - 1)]
        thresholds = []
        step = (len(uniq) - 1) / self.max_thresholds
        for i in range(self.max_thresholds):
            idx = int(round(i * step))
            nxt = min(len(uniq) - 1, idx + 1)
            mid = (uniq[idx] + uniq[nxt]) * 0.5
            if not thresholds or mid > thresholds[-1]:
                thresholds.append(mid)
        return thresholds

    def _leaf(self, y_idx, weights, n_classes):
        counts = [0.0] * n_classes
        for cls_i, w in zip(y_idx, weights):
            counts[cls_i] += w
        total = sum(counts)
        if total <= 0.0:
            probs = [round(1.0 / n_classes, 5)] * n_classes
        else:
            probs = [round(c / total, 5) for c in counts]
        return {'p': probs}

    def _build_tree(self, X, y_idx, weights, indices, depth, n_classes, k_features, rng, importances):
        sub_y = [y_idx[i] for i in indices]
        sub_w = [weights[i] for i in indices]
        if depth >= self.max_depth or len(indices) < 2 * self.min_samples_leaf or len(set(sub_y)) <= 1:
            return self._leaf(sub_y, sub_w, n_classes)

        parent_counts = [0.0] * n_classes
        for cls_i, w in zip(sub_y, sub_w):
            parent_counts[cls_i] += w
        parent_total = sum(parent_counts)
        parent_gini = self._gini_from_weights(parent_counts, parent_total)
        if parent_gini <= 1e-9:
            return self._leaf(sub_y, sub_w, n_classes)

        features = rng.sample(range(self.n_features), k_features)
        best_gain = 1e-9
        best_feat = None
        best_thresh = None
        best_left = None
        best_right = None

        for feat in features:
            pairs = sorted(((X[i][feat], y_idx[i], weights[i], i) for i in indices), key=lambda item: item[0])
            if pairs[-1][0] - pairs[0][0] <= 1e-12:
                continue
            thresholds = self._candidate_thresholds([item[0] for item in pairs])
            if not thresholds:
                continue
            left_counts = [0.0] * n_classes
            left_total = 0.0
            left_n = 0
            cursor = 0
            n_pairs = len(pairs)
            for thresh in thresholds:
                while cursor < n_pairs and pairs[cursor][0] <= thresh:
                    _, cls_i, w, _ = pairs[cursor]
                    left_counts[cls_i] += w
                    left_total += w
                    left_n += 1
                    cursor += 1
                right_n = n_pairs - left_n
                if left_n < self.min_samples_leaf or right_n < self.min_samples_leaf:
                    continue
                right_total = parent_total - left_total
                if left_total <= 0.0 or right_total <= 0.0:
                    continue
                right_counts = [parent_counts[c] - left_counts[c] for c in range(n_classes)]
                weighted_gini = (
                    (left_total / parent_total) * self._gini_from_weights(left_counts, left_total)
                    + (right_total / parent_total) * self._gini_from_weights(right_counts, right_total)
                )
                gain = parent_gini - weighted_gini
                if gain > best_gain:
                    best_gain = gain
                    best_feat = feat
                    best_thresh = thresh
                    best_left = [pairs[k][3] for k in range(cursor)]
                    best_right = [pairs[k][3] for k in range(cursor, n_pairs)]

        if best_feat is None:
            return self._leaf(sub_y, sub_w, n_classes)

        importances[best_feat] += best_gain * parent_total
        return {
            'f': best_feat,
            't': round(best_thresh, 6),
            'l': self._build_tree(X, y_idx, weights, best_left, depth + 1, n_classes, k_features, rng, importances),
            'r': self._build_tree(X, y_idx, weights, best_right, depth + 1, n_classes, k_features, rng, importances),
        }

    @staticmethod
    def _tree_proba(node, x):
        while 'f' in node:
            node = node['l'] if x[node['f']] <= node['t'] else node['r']
        return node['p']

    def fit(self, X, y):
        """Wytrenuj klasyfikator Random Forest na zbiorze etykietowanym."""
        if not X or len(X) != len(y):
            raise ValueError('RandomForestClassifier wymaga niepustych i zgodnych list X oraz y.')
        clean_X = [_clean_vector(row) for row in X]
        self.n_features = len(clean_X[0])
        self.classes = sorted(set(y))
        class_to_idx = {label: i for i, label in enumerate(self.classes)}
        y_idx = [class_to_idx[label] for label in y]
        n = len(clean_X)
        n_classes = len(self.classes)

        if self.class_weight == 'balanced':
            counts = Counter(y_idx)
            class_w = {c: n / (n_classes * count) for c, count in counts.items()}
            weights = [class_w[c] for c in y_idx]
        else:
            weights = [1.0] * n

        k_features = max(1, min(self.n_features, int(round(math.sqrt(self.n_features)))))
        rng = random.Random(self.random_state)
        self.trees = []
        raw_importances = [0.0] * self.n_features
        by_class = {}
        for idx, c in enumerate(y_idx):
            by_class.setdefault(c, []).append(idx)

        for _ in range(self.n_estimators):
            # Bootstrap z gwarancją obecności każdej klasy przy niezbalansowanym zbiorze.
            sample_indices = [rng.randrange(n) for _ in range(n)]
            present = {y_idx[i] for i in sample_indices}
            for cls_i, pool in by_class.items():
                if cls_i not in present:
                    sample_indices[rng.randrange(n)] = rng.choice(pool)
            tree = self._build_tree(
                clean_X, y_idx, weights, sample_indices, 0, n_classes, k_features, rng, raw_importances
            )
            self.trees.append(tree)

        total_imp = sum(raw_importances)
        if total_imp > 0.0:
            self.feature_importances = [round(v / total_imp, 5) for v in raw_importances]
        else:
            self.feature_importances = [round(1.0 / self.n_features, 5)] * self.n_features
        return self

    def predict_proba(self, x):
        """Zwróć słownik {klasa: prawdopodobieństwo} uśredniony po wszystkich drzewach."""
        if not self.trees:
            raise RuntimeError('RandomForestClassifier nie został wytrenowany.')
        vec = _clean_vector(x, self.n_features)
        n_classes = len(self.classes)
        totals = [0.0] * n_classes
        for tree in self.trees:
            probs = self._tree_proba(tree, vec)
            for i in range(n_classes):
                totals[i] += probs[i]
        inv = 1.0 / len(self.trees)
        return {self.classes[i]: totals[i] * inv for i in range(n_classes)}

    def predict(self, x):
        probs = self.predict_proba(x)
        return max(probs.items(), key=lambda item: (item[1], item[0]))[0]

    def to_dict(self):
        return {
            'n_estimators': self.n_estimators,
            'max_depth': self.max_depth,
            'min_samples_leaf': self.min_samples_leaf,
            'max_thresholds': self.max_thresholds,
            'class_weight': self.class_weight,
            'random_state': self.random_state,
            'classes': self.classes,
            'n_features': self.n_features,
            'feature_importances': self.feature_importances,
            'trees': self.trees,
        }

    @classmethod
    def from_dict(cls, data):
        obj = cls(
            n_estimators=data['n_estimators'],
            max_depth=data['max_depth'],
            min_samples_leaf=data.get('min_samples_leaf', 2),
            max_thresholds=data.get('max_thresholds', 24),
            class_weight=data.get('class_weight', 'balanced'),
            random_state=data.get('random_state', 42),
        )
        obj.classes = list(data['classes'])
        obj.n_features = int(data['n_features'])
        obj.feature_importances = list(data.get('feature_importances', []))
        obj.trees = data['trees']
        return obj


def stratified_group_split(X, y, groups, test_size=0.25, random_state=42):
    """Podziel dane na train/test warstwowo po klasach i całych epizodach czasowych."""
    rng = random.Random(random_state)
    group_classes = {}
    group_indices = {}
    for idx, (label, grp) in enumerate(zip(y, groups)):
        group_indices.setdefault(grp, []).append(idx)
        group_classes.setdefault(grp, Counter())[label] += 1

    by_majority = {}
    for grp, counts in group_classes.items():
        majority = counts.most_common(1)[0][0]
        by_majority.setdefault(majority, []).append(grp)

    train_idx, test_idx = [], []
    for label in sorted(by_majority):
        grps = list(by_majority[label])
        rng.shuffle(grps)
        if len(grps) == 1:
            # Pojedynczy epizod dla klasy: podziel chronologicznie (koniec do testu).
            indices = group_indices[grps[0]]
            cut = max(1, int(round(len(indices) * (1.0 - test_size))))
            train_idx.extend(indices[:cut])
            test_idx.extend(indices[cut:] if cut < len(indices) else indices[-1:])
            continue
        n_test = max(1, int(round(len(grps) * test_size)))
        n_test = min(len(grps) - 1, n_test)
        test_grps = set(grps[:n_test])
        for grp in grps:
            if grp in test_grps:
                test_idx.extend(group_indices[grp])
            else:
                train_idx.extend(group_indices[grp])
    return train_idx, test_idx


def classification_metrics(y_true, y_pred):
    """Oblicz accuracy, macro F1 oraz metryki precision/recall/F1 dla każdej klasy."""
    labels = sorted(set(y_true) | set(y_pred))
    total = len(y_true)
    correct = sum(1 for a, b in zip(y_true, y_pred) if a == b)
    per_class = {}
    f1_values = []
    for label in labels:
        tp = sum(1 for a, b in zip(y_true, y_pred) if a == label and b == label)
        fp = sum(1 for a, b in zip(y_true, y_pred) if a != label and b == label)
        fn = sum(1 for a, b in zip(y_true, y_pred) if a == label and b != label)
        support = tp + fn
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        per_class[label] = {
            'precision': round(prec, 4),
            'recall': round(rec, 4),
            'f1': round(f1, 4),
            'support': support,
        }
        if support > 0:
            f1_values.append(f1)
    return {
        'accuracy': round(correct / total, 4) if total else 0.0,
        'macro_f1': round(sum(f1_values) / len(f1_values), 4) if f1_values else 0.0,
        'total_samples': total,
        'per_class': per_class,
    }


def binary_anomaly_metrics(y_true_anomaly, y_pred_anomaly):
    """Oblicz metryki binarnej detekcji anomalii (precision, recall, F1, FPR)."""
    tp = sum(1 for a, b in zip(y_true_anomaly, y_pred_anomaly) if a and b)
    fp = sum(1 for a, b in zip(y_true_anomaly, y_pred_anomaly) if (not a) and b)
    fn = sum(1 for a, b in zip(y_true_anomaly, y_pred_anomaly) if a and (not b))
    tn = sum(1 for a, b in zip(y_true_anomaly, y_pred_anomaly) if (not a) and (not b))
    total = tp + fp + fn + tn
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    return {
        'accuracy': round((tp + tn) / total, 4) if total else 0.0,
        'precision': round(prec, 4),
        'recall': round(rec, 4),
        'f1': round(f1, 4),
        'fpr': round(fpr, 4),
        'tp': tp,
        'fp': fp,
        'fn': fn,
        'tn': tn,
    }
