"""Zakładka interfejsu SCADA prezentująca działanie i metryki hybrydowego modelu ML."""
import tkinter as tk
from tkinter import ttk

from ml_features import (
    FAMILY_SUBSTATION,
    FAMILY_TURBINE,
    FEATURE_LABELS_PL,
    scenario_alert_type,
    scenario_label,
)
from telemetry_tiles import device_title


DETECTOR_LABELS = {
    'hybrid': 'Hybryda (RF + IF)',
    'random_forest': 'Random Forest',
    'isolation_forest': 'Isolation Forest (OOD)',
}


class MLAnalysisPanel(ttk.Frame):
    """Panel podglądu predykcji na żywo, metryk walidacji i sterowania modelem ML."""

    def __init__(self, master, *, ml_enabled_var, on_toggle_ml, on_retrain, on_reset_buffer):
        super().__init__(master, padding=(12, 10, 12, 8))
        self.ml_enabled_var = ml_enabled_var
        self._on_toggle_ml = on_toggle_ml
        self._on_retrain = on_retrain
        self._on_reset_buffer = on_reset_buffer
        self.summary_var = tk.StringVar(master=self, value='Model ML: oczekiwanie na inicjalizację.')
        self.train_status_var = tk.StringVar(master=self, value='')
        self._build()

    def _build(self):
        ttk.Label(self, text='Hybrydowa analiza ML (Isolation Forest + Random Forest)',
                  style='Metric.TLabel').pack(anchor='w')
        ttk.Label(self,
                  text='Niezależna ocena telemetrii odebranej przez broker MQTT: rozpoznaje znane awarie, '
                       'manipulacje telemetrią oraz nieznane anomalie poza rozkładem (OOD).',
                  style='Muted.TLabel', wraplength=1200).pack(anchor='w', pady=(2, 6))

        controls = ttk.LabelFrame(self, text='Sterowanie i stan modelu', padding=(10, 7))
        controls.pack(fill='x', pady=(0, 8))
        top_row = ttk.Frame(controls)
        top_row.pack(fill='x')
        self.enable_check = ttk.Checkbutton(
            top_row,
            text='Aktywna analiza ML na żywo (uzupełnia brakujące flagi anomalii i raporty incydentów)',
            variable=self.ml_enabled_var,
            command=self._on_toggle_ml,
        )
        self.enable_check.pack(side='left')
        self.reset_button = ttk.Button(top_row, text='Resetuj bufor czasowy', command=self._on_reset_buffer)
        self.reset_button.pack(side='right', padx=(6, 0))
        self.retrain_button = ttk.Button(top_row, text='Przetrenuj model', style='Accent.TButton',
                                         command=self._on_retrain)
        self.retrain_button.pack(side='right')
        ttk.Label(controls, textvariable=self.summary_var, style='Muted.TLabel',
                  wraplength=1200).pack(anchor='w', pady=(6, 0))
        self.train_status_label = ttk.Label(controls, textvariable=self.train_status_var,
                                            foreground='#087e78', wraplength=1200)
        self.train_status_label.pack(anchor='w', pady=(2, 0))

        live_box = ttk.LabelFrame(self, text='Bieżące oceny urządzeń (po odbiorze z MQTT)', padding=(8, 6))
        live_box.pack(fill='x', pady=(0, 8))
        columns = ('device', 'status', 'label', 'score', 'rf', 'iforest', 'detector', 'applied')
        self.pred_tree = ttk.Treeview(live_box, columns=columns, show='headings', height=4)
        headings = (
            ('device', 'Urządzenie', 190, 'w'),
            ('status', 'Alert ML', 110, 'center'),
            ('label', 'Rozpoznany scenariusz', 235, 'w'),
            ('score', 'Wynik ML', 85, 'center'),
            ('rf', 'Pewność RF', 95, 'center'),
            ('iforest', 'Isolation Forest', 145, 'center'),
            ('detector', 'Detektor', 165, 'w'),
            ('applied', 'Tryb oceny', 170, 'w'),
        )
        for col, title, width, anchor in headings:
            self.pred_tree.heading(col, text=title)
            self.pred_tree.column(col, width=width, minwidth=70, anchor=anchor)
        self.pred_tree.tag_configure('normal', foreground='#23663b')
        self.pred_tree.tag_configure('anomaly', background='#fdecec', foreground='#a32424')
        self.pred_tree.tag_configure('failure', background='#fdecec', foreground='#a32424')
        self.pred_tree.tag_configure('attack', background='#fff4e5', foreground='#9a4a00')
        self.pred_tree.tag_configure('ood', background='#fff4e5', foreground='#9a4a00')
        self.pred_tree.pack(fill='x', expand=True)

        bottom = ttk.Frame(self)
        bottom.pack(fill='both', expand=True)
        bottom.columnconfigure(0, weight=1, uniform='ml_bottom')
        bottom.columnconfigure(1, weight=1, uniform='ml_bottom')
        bottom.rowconfigure(0, weight=1)

        left = ttk.Frame(bottom, style='Surface.TFrame', padding=(12, 9, 12, 10))
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 5))
        ttk.Label(left, text='Raport walidacji modelu (train / test)', style='SurfaceTitle.TLabel').pack(anchor='w')
        ttk.Label(left, text='Metryki dla znanych scenariuszy i test nieznanych anomalii OOD',
                  style='SurfaceMuted.TLabel').pack(anchor='w', pady=(0, 6))
        metrics_frame = ttk.Frame(left)
        metrics_frame.pack(fill='both', expand=True)
        self.metrics_text = tk.Text(
            metrics_frame, height=12, wrap='word', state='disabled',
            background='#f7fbfb', foreground='#172f39', relief='flat', borderwidth=0,
            padx=10, pady=8, font=('Consolas', 9),
        )
        metrics_scrollbar = ttk.Scrollbar(metrics_frame, orient='vertical', command=self.metrics_text.yview)
        self.metrics_text.configure(yscrollcommand=metrics_scrollbar.set)
        self.metrics_text.pack(side='left', fill='both', expand=True)
        metrics_scrollbar.pack(side='right', fill='y')

        right = ttk.Frame(bottom, style='Surface.TFrame', padding=(12, 9, 12, 10))
        right.grid(row=0, column=1, sticky='nsew', padx=(5, 0))
        ttk.Label(right, text='Najważniejsze cechy i dziennik zmian ML', style='SurfaceTitle.TLabel').pack(anchor='w')
        ttk.Label(right, text='Wagi cech z Random Forest oraz ostatnie przejścia stanów wykryte przez model',
                  style='SurfaceMuted.TLabel').pack(anchor='w', pady=(0, 6))
        self.details_text = tk.Text(
            right, height=12, wrap='word', state='disabled',
            background='#f7fbfb', foreground='#172f39', relief='flat', borderwidth=0,
            padx=10, pady=8, font=('Consolas', 9),
        )
        self.details_text.pack(fill='both', expand=True)

    @staticmethod
    def _set_text(widget, content):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('1.0', content)
        widget.yview_moveto(0)
        widget.configure(state='disabled')

    def set_training_state(self, running, message=''):
        self.retrain_button.configure(state='disabled' if running else 'normal')
        self.train_status_var.set(message)

    def refresh(self, status_snapshot, enabled):
        if not status_snapshot or not status_snapshot.get('loaded'):
            self.summary_var.set('Model ML nie jest załadowany. Kliknij „Przetrenuj model” lub uruchom Aplikacja/train_ml.py.')
            for item in self.pred_tree.get_children():
                self.pred_tree.delete(item)
            self._set_text(self.metrics_text, 'Brak załadowanego modelu ML.')
            self._set_text(self.details_text, 'Brak danych do wyświetlenia.')
            return

        meta = status_snapshot.get('metadata', {})
        trained_at = str(meta.get('trained_at_utc') or 'nieznany')[:19].replace('T', ' ')
        mode_text = 'AKTYWNA' if enabled else 'WSTRZYMANA'
        self.summary_var.set(
            f'Status: {mode_text}  •  Ocenionych ramek: {status_snapshot["total_evaluated"]}  •  '
            f'Wykrytych anomalii: {status_snapshot["total_anomalies"]}  •  '
            f'Trening (UTC): {trained_at}  •  Model: {status_snapshot.get("model_path") or "w pamięci"}'
        )

        for item in self.pred_tree.get_children():
            self.pred_tree.delete(item)
        predictions = status_snapshot.get('latest_predictions', {})
        for device_id, pred in sorted(predictions.items()):
            title = device_title(device_id, {'device_name': pred.get('device_name', device_id)})
            is_anom = pred.get('is_anomaly', False)
            alert_type = scenario_alert_type(pred.get('predicted_class'))
            if is_anom:
                status_label = f'{alert_type} ML' if alert_type else 'ANOMALIA'
            else:
                status_label = 'BEZ ANOMALII'
            if is_anom and alert_type == 'ATAK':
                tag = 'attack'
            elif is_anom and alert_type == 'AWARIA':
                tag = 'failure'
            elif pred.get('detector') == 'isolation_forest' and is_anom:
                tag = 'ood'
            else:
                tag = 'anomaly' if is_anom else 'normal'
            if_text = f"{pred.get('iforest_score', 0.0):.3f} / {pred.get('iforest_threshold', 0.0):.3f}"
            if pred.get('iforest_anomaly'):
                if_text += ' (!)'
            applied = 'Zastosowano do SCADA' if pred.get('applied_to_record') else 'Porównanie z zewnętrznym API'
            self.pred_tree.insert(
                '', 'end',
                values=(
                    title,
                    status_label,
                    pred.get('predicted_label', '—'),
                    f"{pred.get('anomaly_score', 0.0):.3f}",
                    f"{pred.get('rf_confidence', 0.0):.1%}",
                    if_text,
                    DETECTOR_LABELS.get(pred.get('detector', ''), pred.get('detector', '—')),
                    applied,
                ),
                tags=(tag,),
            )

        metrics_lines = []
        detail_lines = ['--- Najważniejsze cechy (Random Forest) ---']
        families = status_snapshot.get('families', {})
        for family, heading in (
            (FAMILY_TURBINE, 'Turbiny'),
            (FAMILY_SUBSTATION, 'Stacja transformatorowa'),
        ):
            info = families.get(family)
            if not info:
                continue
            fmeta = info.get('metadata', {})
            cls_m = fmeta.get('classification_metrics', {})
            bin_m = fmeta.get('binary_anomaly_metrics', {})
            if_m = fmeta.get('isolation_forest_metrics', {})
            metrics_lines.append(f'[{heading}]')
            metrics_lines.append(
                f"  Drzewa: RF={info.get('rf_trees', 0)}, IF={info.get('if_trees', 0)}  |  "
                f"Próbki train/test: {fmeta.get('train_samples', 0)} / {fmeta.get('test_samples', 0)}"
            )
            metrics_lines.append(
                f"  Parametry: {len(info.get('feature_names', []))} cech, "
                f"próg RF={info.get('rf_threshold', 0.0):.2f}, "
                f"próg IF={info.get('if_threshold', 0.0):.4f}"
            )
            sources = fmeta.get('data_sources', {})
            if sources:
                source_summary = ', '.join(f'{name}: {count}' for name, count in sorted(sources.items()))
                metrics_lines.append(f'  Źródła danych: {source_summary}')
            if cls_m:
                metrics_lines.append(
                    f"  Klasyfikacja wieloklasowa: Accuracy={cls_m.get('accuracy', 0.0):.2%}, "
                    f"Macro F1={cls_m.get('macro_f1', 0.0):.2%}"
                )
            if bin_m:
                metrics_lines.append(
                    f"  Detekcja anomalii: Precision={bin_m.get('precision', 0.0):.2%}, "
                    f"Recall={bin_m.get('recall', 0.0):.2%}, F1={bin_m.get('f1', 0.0):.2%}, "
                    f"FPR={bin_m.get('fpr', 0.0):.2%}"
                )
                for class_name, stats in cls_m.get('per_class', {}).items():
                    if not stats.get('support', 0):
                        continue
                    metrics_lines.append(
                        f"    {scenario_label(class_name)}: "
                        f"P={stats.get('precision', 0.0):.2%}, "
                        f"R={stats.get('recall', 0.0):.2%}, "
                        f"F1={stats.get('f1', 0.0):.2%} "
                        f"(n={stats['support']})"
                    )
            if if_m:
                metrics_lines.append(
                    f"  Isolation Forest (OOD): próg={if_m.get('threshold', 0.0):.4f}, "
                    f"recall nieznanych OOD={if_m.get('unseen_ood_recall', 0.0):.2%}, "
                    f"FPR normalnych={if_m.get('normal_test_fpr', 0.0):.2%}"
                )
            metrics_lines.append('')

            detail_lines.append(f'\n[{heading}]')
            for feat in fmeta.get('top_features', [])[:5]:
                fname = feat['feature']
                detail_lines.append(f"  • {FEATURE_LABELS_PL.get(fname, fname)}: {feat['importance']:.1%}")

        detail_lines.append('\n--- Ostatnie wykryte zmiany stanu ML ---')
        recent = status_snapshot.get('recent_detections', [])
        if not recent:
            detail_lines.append('  Brak zarejestrowanych zmian w tej sesji.')
        else:
            for item in recent[:12]:
                stamp = str(item.get('time', ''))[11:19]
                if item.get('is_anomaly'):
                    mark = scenario_alert_type(item.get('predicted_class')) or 'ANOMALIA'
                else:
                    mark = 'NORMALNA'
                detail_lines.append(
                    f"  [{stamp} UTC] {item.get('device_id')} -> {mark}: "
                    f"{item.get('predicted_label')} (wynik {item.get('anomaly_score', 0.0):.2f})"
                )

        self._set_text(self.metrics_text, '\n'.join(metrics_lines).strip() or 'Brak metryk walidacji.')
        self._set_text(self.details_text, '\n'.join(detail_lines).strip())
