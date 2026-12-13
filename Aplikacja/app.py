"""Interaktywne, lokalne laboratorium Eco-Wind. Python 3 + tkinter."""
import csv
import json
from queue import Empty, Queue
import threading
import time

from project_paths import prepare_imports
prepare_imports()

from telemetry_api import fetch_telemetry, load_archived_telemetry
from telemetry_settings import DEFAULT_URL, LOCAL_URL, selected_url, source_id
from local_broker import LocalBroker
from zarzadzanie_symulatorem import LocalSimulatorManager
from telemetry_mqtt import TelemetryBridge
from local_tls import TLS_DIR
from historia_pomiarow import MeasurementHistoryManager, ReportsManager
from api_charts import TelemetryChart
from devices import DEVICE_ORDER, DEVICES, TURBINE_NUMBERS, device_sort_key
from json_panel import JsonPanel
from report_history_panel import ReportHistoryPanel
from telemetry_tiles import DeviceCard, device_title
from ml_detector import HybridTelemetryAnalyzer
from ml_features import scenario_alert_type
from ml_panel import MLAnalysisPanel
from train_ml import train_and_save_model
import ui_theme as theme
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from engine import Farm
from mqtt_sender import MQTTConfig, MQTTTransport
from Raporty.Konfiguracja.logger import zapisz_zdarzenie
from Raporty.Konfiguracja.telemetria_incydentow import IncidentTelemetryManager
from Raporty.Konfiguracja.pracownik_telemetrii import IncidentTelemetryWorker


class EcoWindApp(tk.Tk):
    def __init__(self, broker=None, local_simulator=None, ml_analyzer=None, ml_enabled=True):
        super().__init__()
        self.title('Eco-Wind · symulator telemetrii farmy')
        self.geometry('1400x850')
        self.minsize(900, 650)
        self.farm = Farm(count=len(TURBINE_NUMBERS), seed=123, turbine_numbers=TURBINE_NUMBERS)
        self.running = False
        self.timer = None
        self.latest = {}
        self.events = []
        self.events_dropped = 0
        self.mqtt = MQTTTransport()
        self.broker = broker
        self.local_simulator = local_simulator
        self.api_bridge = TelemetryBridge() if broker else None
        self.ml_analyzer = HybridTelemetryAnalyzer.load_default() if ml_analyzer is None else ml_analyzer
        self.ml_enabled = tk.BooleanVar(master=self, value=bool(ml_enabled))
        self.ml_training = False
        self.ml_train_results = Queue()
        self.mqtt_active = False
        self.mqtt_timer = None
        self.mqtt_delivered = 0
        self.mqtt_rejected = 0
        self.api_results = Queue()
        self.api_busy = False
        self.api_scheduled_pending = False
        self.api_manual_pending = False
        try:
            self.api_source = selected_url()
        except ValueError:
            self.api_source = None
        self.api_records = ({item['device_id']: item for item in load_archived_telemetry()}
                            if self.api_source == DEFAULT_URL else {})
        self.api_current_ids = set()
        self.selected_device = None
        self.selected_metric = None
        self.selected_tiles = set()
        self._json_device = None
        self._json_text = None
        self.api_last_time = None
        self.api_is_simulation = False
        self.api_timer = None
        self.api_poll_timer = None
        self.api_anomaly_state = {}
        self.incident_log_error = False
        self.telemetry_worker = IncidentTelemetryWorker(ReportsManager(IncidentTelemetryManager(), MeasurementHistoryManager()))
        self.retired_telemetry_workers = []
        self.telemetry_error = None
        self.closing = False
        self._build()
        if self.local_simulator:
            self.local_simulator.set_enabled(self.api_source == LOCAL_URL)
            self.local_simulator.start()
        if self.broker:
            self.broker.start()
        self.api_refresh_cards()
        self.refresh_ml_panel()
        self.step()  # Przygotuj początkowy krok symulacji MQTT.
        self.poll_mqtt()
        self.api_request()
        self.api_next = time.monotonic() + 1
        self.schedule_api()
        self.poll_api()
        self.protocol('WM_DELETE_WINDOW', self.close)

    def _build(self):
        theme.configure(self)
        top = ttk.Frame(self, style='Header.TFrame', padding=(24, 6, 24, 6))
        top.pack(fill='x')
        title_row = ttk.Frame(top, style='Header.TFrame')
        title_row.pack(fill='x')
        brand = ttk.Frame(title_row, style='Header.TFrame')
        brand.pack(side='left')
        ttk.Label(brand, text='ECO-WIND  /  CENTRUM TELEMETRII', style='Eyebrow.TLabel').pack(anchor='w')
        ttk.Label(brand, text='Przegląd farmy', style='Brand.TLabel').pack(anchor='w')
        ttk.Label(title_row, text='API  /  MQTT  /  SCENARIUSZ 7', style='HeaderMuted.TLabel').pack(side='right', anchor='s')
        status_row = ttk.Frame(self, padding=(24, 4, 24, 0))
        status_row.pack(fill='x')
        self.api_anomaly_summary = tk.StringVar(value='Alerty i anomalie: oczekiwanie na dane.')
        self.api_anomaly_label = ttk.Label(status_row, textvariable=self.api_anomaly_summary,
                                           foreground='#775500', wraplength=1250)
        self.api_anomaly_label.pack(anchor='w')
        self.telemetry_status = tk.StringVar(value='')
        error_label = ttk.Label(status_row, textvariable=self.telemetry_status, foreground='#a32424',
                                wraplength=1250)
        def show_telemetry_error(*_):
            if self.telemetry_status.get():
                error_label.pack(anchor='w')
            else:
                error_label.pack_forget()
        self.telemetry_status.trace_add('write', show_telemetry_error)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True, padx=20, pady=(6, 12))
        api_page = ttk.Frame(self.notebook, padding=(10, 9, 10, 8))
        self.json_panel = JsonPanel(self.notebook)
        mqtt_page = ttk.Frame(self.notebook, padding=(12, 10, 12, 8))
        self.ml_panel = MLAnalysisPanel(
            self.notebook,
            ml_enabled_var=self.ml_enabled,
            on_toggle_ml=self.toggle_ml_analysis,
            on_retrain=self.retrain_ml_model,
            on_reset_buffer=self.reset_ml_buffer,
        )
        self.notebook.add(api_page, text='Telemetria API')
        self.report_history_panel = ReportHistoryPanel(self.notebook)
        self.notebook.add(self.report_history_panel, text='Historia raportów')
        self.notebook.add(self.json_panel, text='JSON')
        self.notebook.add(mqtt_page, text='Połączenie MQTT')
        self.notebook.add(self.ml_panel, text='Analiza ML')
        # Panel MQTT pozostaje aktywny, ale nie jest widoczny na pasku zakładek.
        self.notebook.hide(mqtt_page)
        self._api_page(api_page)
        for record in self.api_records.values():
            self.api_charts.register_device(record['device_id'], device_title(record['device_id'], record))
        self.api_charts.seed_devices(self.api_records.values())
        self._mqtt_page(mqtt_page)

    def _api_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 7))
        ttk.Button(toolbar, text='↻  Odśwież', style='Accent.TButton', command=self.api_request).pack(side='left')
        self.api_status = tk.StringVar(value='Dane archiwalne • oczekiwanie na odpowiedź serwera' if self.api_records else 'Brak danych • oczekiwanie na odpowiedź serwera')
        ttk.Label(toolbar, textvariable=self.api_status, style='Muted.TLabel', wraplength=1050).pack(side='left', padx=12)
        self.local_simulator_status = tk.StringVar(value='')
        ttk.Label(page, textvariable=self.local_simulator_status, style='Muted.TLabel').pack(anchor='w')
        self.tiles_container = ttk.Frame(page)
        self.tiles_container.pack(fill='both', expand=True)
        self.tiles_canvas = tk.Canvas(self.tiles_container, height=1, highlightthickness=0, background=theme.BACKGROUND)
        self.tiles_scrollbar = ttk.Scrollbar(self.tiles_container, orient='vertical', command=self.tiles_canvas.yview)
        self.tiles_canvas.configure(yscrollcommand=self._show_device_scrollbar)
        self.tiles_canvas.pack(side='left', fill='both', expand=True)
        self.tiles_frame = ttk.Frame(self.tiles_canvas)
        self.tiles_window = self.tiles_canvas.create_window((0, 0), window=self.tiles_frame, anchor='nw')
        self.tiles_frame.columnconfigure((0, 1, 2), weight=1, uniform='devices')
        self._device_fit_pending = None
        self._device_fit_settle = None
        self._device_watch_timer = self.after(250, self._watch_device_grid)
        self.tiles_frame.bind('<Configure>', self._fit_device_grid)
        self.tiles_canvas.bind('<Configure>', self._resize_device_grid)
        page.bind('<Configure>', self._fit_device_grid, add='+')
        for widget in (self.tiles_canvas, self.tiles_frame):
            for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                widget.bind(event, self._scroll_device_grid)
        self.device_cards = {}

        self.api_charts = TelemetryChart(page, padding=(9, 4, 9, 5))
        # Historia wykresu pozostaje dostępna wewnętrznie, ale nie zajmuje miejsca w widoku.
        self.api_charts.stop_animation()
        self.api_json = None

    def _resize_device_grid(self, event):
        if self.closing:
            return
        self.tiles_canvas.itemconfigure(self.tiles_window, width=event.width)
        self._schedule_device_grid_fit()
        # Zawijanie etykiet zmienia wymagany rozmiar dopiero po przeliczeniu układu Tk.
        if self._device_fit_settle is not None:
            self.after_cancel(self._device_fit_settle)
        self._device_fit_settle = self.after(50, self._settle_device_grid_fit)

    def _settle_device_grid_fit(self):
        self._device_fit_settle = None
        if self.closing:
            return
        self._fit_device_grid()
        if not self.closing and self._device_fit_settle is None:
            self._device_fit_settle = self.after(250, self._finish_device_grid_settle)

    def _finish_device_grid_settle(self):
        self._device_fit_settle = None
        self._fit_device_grid()

    def _schedule_device_grid_fit(self, _event=None):
        if not self.closing and self._device_fit_pending is None:
            self._device_fit_pending = self.after_idle(self._finish_device_grid_fit)

    def _finish_device_grid_fit(self):
        self._device_fit_pending = None
        self._fit_device_grid()

    def _fit_device_grid(self, _event=None):
        if self.closing:
            return
        height = max(self.tiles_frame.winfo_reqheight(), self.tiles_canvas.winfo_height())
        if int(float(self.tiles_canvas.itemcget(self.tiles_window, 'height') or 0)) != height:
            self.tiles_canvas.itemconfigure(self.tiles_window, height=height)
        self.tiles_canvas.configure(scrollregion=self.tiles_canvas.bbox('all'))

    def _watch_device_grid(self):
        self._device_watch_timer = None
        if not self.closing:
            self._fit_device_grid()
            self._device_watch_timer = self.after(250, self._watch_device_grid)

    def _show_device_scrollbar(self, first, last):
        self.tiles_scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.tiles_scrollbar.pack_forget()
        elif not self.tiles_scrollbar.winfo_manager():
            self.tiles_scrollbar.pack(side='right', fill='y', before=self.tiles_canvas)

    def _scroll_device_grid(self, event):
        if self.tiles_canvas.yview() == (0.0, 1.0):
            return None
        steps = -1 if event.num == 4 or event.delta > 0 else 1
        self.tiles_canvas.yview_scroll(steps, 'units')
        return 'break'

    def api_request(self, scheduled=False):
        if self.api_busy:
            # Złącz wielokrotne kliknięcia / przekroczone terminy w jedno
            # oczekujące żądanie każdego rodzaju. Nie uruchamiaj dwóch naraz.
            if scheduled:
                self.api_scheduled_pending = True
            else:
                self.api_manual_pending = True
            return
        self.api_busy = True
        def work():
            try:
                payload = fetch_telemetry()
                bridge = getattr(self, 'api_bridge', None)
                if bridge is not None:
                    if payload.get('_source_id') != source_id(selected_url()):
                        raise RuntimeError('Odrzucono odpowiedź z poprzedniego serwera.')
                    payload = bridge.transfer(payload)
                self.api_results.put((payload, None))
            except Exception as exc:
                self.api_results.put((None, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def schedule_api(self):
        now = time.monotonic()
        if self.api_next <= now:
            self.api_next += int(now - self.api_next) + 1
        self.api_timer = self.after(max(1, round((self.api_next - now) * 1000)), self.api_tick)

    def api_tick(self):
        self.api_request(scheduled=True)
        self.api_next += 1
        self.schedule_api()

    def poll_api(self):
        if hasattr(self, 'api_source'):
            try:
                source = selected_url()
            except ValueError:
                source = None
            if source != self.api_source:
                self.api_source = source
                if self.local_simulator:
                    self.local_simulator.set_enabled(source == LOCAL_URL)
                    self.local_simulator_status.set('Uruchamianie lokalnego symulatora…' if source == LOCAL_URL else '')
                self.api_records.clear()
                self.api_current_ids.clear()
                self.api_last_time = None
                self.api_is_simulation = False
                self.api_anomaly_state.clear()
                self.selected_tiles.clear()
                self.selected_device = None
                for card in self.device_cards.values():
                    card.destroy()
                self.device_cards.clear()
                self.api_charts.mark_unavailable()
                self.api_charts.records.clear()
                self.api_charts.history.devices.clear()
                self._update_chart_selection()
                self.api_refresh_cards()
                self.update_api_anomaly_summary(None)
                self.api_status.set('Zmieniono źródło • oczekiwanie na nowe dane')
                self.telemetry_worker.record_error('Zmieniono serwer telemetryczny.')
                self.telemetry_worker.stop(reason='ZMIANA_SERWERA')
                self.retired_telemetry_workers.append(self.telemetry_worker)
                self.telemetry_worker = IncidentTelemetryWorker(ReportsManager(IncidentTelemetryManager(), MeasurementHistoryManager()))
                if getattr(self, 'ml_analyzer', None) is not None:
                    self.ml_analyzer.reset_state()
                if hasattr(self, 'refresh_ml_panel'):
                    self.refresh_ml_panel()
        if hasattr(self, '_poll_ml_training'):
            self._poll_ml_training()
        simulator = getattr(self, 'local_simulator', None)
        if simulator:
            try:
                while True:
                    kind, message = simulator.events.get_nowait()
                    if self.api_source == LOCAL_URL:
                        self.local_simulator_status.set(message)
            except Empty:
                pass
        bridge = getattr(self, 'api_bridge', None)
        if bridge is not None and not bridge.is_ready and self.api_current_ids:
            message = 'Brak połączenia telemetrii z brokerem MQTT.'
            self.telemetry_worker.record_error(message)
            self.update_api_anomaly_summary(None)
            self.api_charts.mark_unavailable()
            self.api_current_ids.clear()
            self.api_status.set(('SYMULACJA • ' if getattr(self, 'api_is_simulation', False) else '') + 'Dane archiwalne • ' + message)
            self.api_refresh_cards()
        try:
            payload, error = self.api_results.get_nowait()
        except Empty:
            pass
        else:
            self.api_busy = False
            if payload is not None and bridge is not None and not bridge.is_ready:
                payload, error = None, 'Brak połączenia telemetrii z brokerem MQTT.'
            if payload is not None and payload.get('_source_id', source_id(getattr(self, 'api_source', None))) != source_id(getattr(self, 'api_source', None)):
                payload, error = None, 'Odrzucono odpowiedź z poprzedniego serwera.'
            if error is not None:
                self.telemetry_worker.record_error(error)
                self.update_api_anomaly_summary(None)
                self.api_charts.mark_unavailable()
                self.api_current_ids = set()
                last = self.api_last_time or 'brak'
                self.api_status.set(f'Dane archiwalne • ostatni zestaw: {last} • {error}' if self.api_records else f'Brak danych • {error}')
                if getattr(self, 'api_is_simulation', False):
                    self.api_status.set('SYMULACJA • ' + self.api_status.get())
            else:
                ml_enabled = getattr(self, 'ml_enabled', None)
                if getattr(self, 'ml_analyzer', None) is not None and ml_enabled is not None and ml_enabled.get():
                    payload = self.ml_analyzer.analyze_payload(payload)
                self.api_is_simulation = bool(payload.get('simulation'))
                self.telemetry_worker.submit(payload)
                self.update_api_anomaly_summary(payload['data'])
                self.record_api_anomalies(payload['data'])
                for record in payload['data']:
                    self.api_charts.register_device(record['device_id'], device_title(record['device_id'], record))
                self.api_charts.update_records(payload['data'])
                self.api_current_ids = {item['device_id'] for item in payload['data']}
                self.api_records.update({item['device_id']: item for item in payload['data']})
                self.api_last_time = str(payload.get('generated_at') or 'brak')
                if self.api_current_ids:
                    self.api_status.set(f'Ostatni zestaw: {self.api_last_time} • aktualne: {len(self.api_current_ids)} • archiwalne: {len(self.api_records) - len(self.api_current_ids)}')
                elif self.api_records:
                    self.api_status.set(f'Serwer nie zwrócił urządzeń • pokazano dane archiwalne • {self.api_last_time}')
                else:
                    self.api_status.set(f'Brak urządzeń • {self.api_last_time}')
                if self.api_is_simulation:
                    self.api_status.set('SYMULACJA • ' + self.api_status.get())
                if hasattr(self, 'refresh_ml_panel'):
                    self.refresh_ml_panel()
            self.api_refresh_cards()
            if self.api_manual_pending:
                self.api_manual_pending = False
                self.api_request()
            elif self.api_scheduled_pending:
                self.api_scheduled_pending = False
                self.api_request(scheduled=True)
        self.check_telemetry_errors()
        self.api_poll_timer = self.after(50, self.poll_api)

    def refresh_ml_panel(self):
        panel = getattr(self, 'ml_panel', None)
        if panel is None:
            return
        analyzer = getattr(self, 'ml_analyzer', None)
        snapshot = analyzer.snapshot_status() if analyzer is not None else None
        panel.refresh(snapshot, bool(self.ml_enabled.get()))

    def toggle_ml_analysis(self):
        analyzer = getattr(self, 'ml_analyzer', None)
        if analyzer is not None and self.ml_enabled.get():
            analyzer.reset_state()
        self.refresh_ml_panel()

    def reset_ml_buffer(self):
        analyzer = getattr(self, 'ml_analyzer', None)
        if analyzer is not None:
            analyzer.reset_state()
        self.refresh_ml_panel()

    def retrain_ml_model(self):
        if self.ml_training:
            return
        self.ml_training = True
        if hasattr(self, 'ml_panel'):
            self.ml_panel.set_training_state(True, 'Trwa trenowanie modelu hybrydowego (Isolation Forest + Random Forest)…')
        def work():
            try:
                analyzer = train_and_save_model()
                self.ml_train_results.put((analyzer, None))
            except Exception as exc:
                self.ml_train_results.put((None, str(exc)))
        threading.Thread(target=work, name='ml-training', daemon=True).start()

    def _poll_ml_training(self):
        results = getattr(self, 'ml_train_results', None)
        if results is None:
            return
        try:
            while True:
                analyzer, error = results.get_nowait()
                self.ml_training = False
                if error is not None:
                    if hasattr(self, 'ml_panel'):
                        self.ml_panel.set_training_state(False, f'Błąd treningu modelu ML: {error}')
                else:
                    self.ml_analyzer = analyzer
                    if hasattr(self, 'ml_panel'):
                        self.ml_panel.set_training_state(False, 'Zakończono trening i przeładowano model ML.')
                    self.refresh_ml_panel()
        except Empty:
            pass

    def check_telemetry_errors(self):
        for worker in [self.telemetry_worker, *getattr(self, 'retired_telemetry_workers', [])]:
            try:
                while True:
                    self.telemetry_error = worker.errors.get_nowait()
            except Empty:
                pass
        if self.telemetry_error:
            self.telemetry_status.set('Błąd zapisu raportu telemetrycznego — raport może być niepełny. '
                                      + str(self.telemetry_error))

    @staticmethod
    def _format_ml_alerts(records):
        alerts = {}
        for record in records:
            if not isinstance(record, dict):
                continue
            prediction = record.get('ml_analysis')
            if not isinstance(prediction, dict) or prediction.get('is_anomaly') is not True:
                continue
            alert_type = scenario_alert_type(prediction.get('predicted_class'))
            if alert_type is None:
                continue
            device = str(record.get('device_name') or record.get('device_id') or 'Urządzenie')
            label = str(prediction.get('predicted_label') or prediction.get('predicted_class') or 'Anomalia')
            score = prediction.get('anomaly_score')
            score_text = (f' (wynik ML {score:.2f})'
                          if isinstance(score, (int, float)) and not isinstance(score, bool) else '')
            comparison = (' — porównanie ML; flaga API zachowana'
                          if prediction.get('applied_to_record') is False else '')
            alerts.setdefault(alert_type, []).append(
                f'{device} — {label}{score_text}{comparison}'
            )

        messages = []
        for alert_type in ('AWARIA', 'ATAK', 'ANOMALIA OOD'):
            items = alerts.get(alert_type, [])
            if not items:
                continue
            shown = ', '.join(items[:3])
            remainder = f' i {len(items) - 3} innych' if len(items) > 3 else ''
            messages.append(f'ALERT {alert_type}: {shown}{remainder}.')
        return '  |  '.join(messages)

    def update_api_anomaly_summary(self, records):
        """Podsumuj flagi poszczególnych urządzeń z ostatniej odpowiedzi."""
        if records is None:
            message = 'Anomalie API: dane nieaktualne — nie można potwierdzić bieżącego stanu.'
            last_active = [item for key, item in self.api_records.items()
                           if item.get('is_anomaly') is True or self.api_anomaly_state.get(key) is True]
            if last_active:
                names = [str(item.get('device_name') or item['device_id']) for item in last_active[:3]]
                message += f" Ostatnio zgłoszono: {', '.join(names)}."
            color = '#775500'
        elif not records:
            message = 'Anomalie API: serwer nie zwrócił urządzeń; stan jest nieznany.'
            color = '#775500'
        else:
            affected = [item for item in records if item.get('is_anomaly') is True]
            unknown = sum(type(item.get('is_anomaly')) is not bool for item in records)
            unclassified_simulation = unknown == len(records) and all(
                isinstance(item.get('simulation'), dict) and item['simulation'].get('simulated') is True
                for item in records)
            if affected:
                names = []
                for item in affected[:3]:
                    label = str(item.get('device_name') or item['device_id'])
                    ml_info = item.get('ml_analysis')
                    if isinstance(ml_info, dict) and ml_info.get('applied_to_record') and ml_info.get('predicted_label'):
                        label = f"{label} ({ml_info['predicted_label']})"
                    names.append(label)
                remainder = f' i {len(affected) - 3} innych' if len(affected) > 3 else ''
                message = f"Anomalia API: {len(affected)} urządzeń — {', '.join(names)}{remainder}."
                color = '#a32424'
            elif unclassified_simulation:
                message = 'Anomalie: dane symulowane oczekują na analizę.'
                color = '#775500'
            elif unknown:
                message = 'Anomalie API: brak potwierdzonych anomalii w otrzymanych danych.'
                color = '#775500'
            else:
                message = 'Anomalie API: brak anomalii w ostatnio otrzymanych danych.'
                color = '#23663b'
            if unknown:
                if not unclassified_simulation:
                    message += f' Nieznany stan: {unknown} urządzeń.'
                last_active = [item for item in records
                               if type(item.get('is_anomaly')) is not bool and
                               (self.api_anomaly_state.get(item['device_id']) is True or
                                self.api_records.get(item['device_id'], {}).get('is_anomaly') is True)]
                if last_active:
                    names = [str(item.get('device_name') or item['device_id']) for item in last_active[:3]]
                    message += f" Ostatnie zgłoszenia nieaktualne: {', '.join(names)}."
            missing = set(self.api_records) - {item['device_id'] for item in records}
            if missing:
                message += f' Brak bieżących danych: {len(missing)} urządzeń.'
                if not affected:
                    color = '#775500'
                last_active = [self.api_records[key] for key in sorted(missing)
                               if self.api_records[key].get('is_anomaly') is True
                               or self.api_anomaly_state.get(key) is True]
                if last_active:
                    names = [str(item.get('device_name') or item['device_id']) for item in last_active[:3]]
                    message += f" Ostatnie zgłoszenia nieaktualne: {', '.join(names)}."
        ml_enabled = getattr(self, 'ml_enabled', None)
        if records is not None and ml_enabled is not None and ml_enabled.get():
            ml_alerts = self._format_ml_alerts(records)
            if ml_alerts:
                message = f'{ml_alerts}  |  {message}'
                color = '#a32424'
        self.api_anomaly_summary.set(message)
        self.api_anomaly_label.configure(foreground=color)

    def api_refresh_cards(self):
        if self.selected_device not in self.api_records:
            self.selected_device = next(iter(self.api_records), None)
        valid = {(device_id, metric) for device_id, metric in self.selected_tiles
                 if device_id in self.api_records and metric in self.api_records[device_id].get('metrics', {})}
        if valid != self.selected_tiles:
            self.selected_tiles = valid
            self._update_chart_selection()
        display_ids = DEVICE_ORDER
        for device_id in self.device_cards.keys() - set(display_ids):
            self.device_cards.pop(device_id).destroy()
        for index, device_id in enumerate(display_ids):
            available = device_id in self.api_records
            record = self.api_records.get(device_id, {'device_id': device_id,
                                                       'device_name': DEVICES.get(device_id, device_id), 'metrics': {}})
            if device_id not in self.device_cards:
                self.device_cards[device_id] = DeviceCard(self.tiles_frame, device_id,
                                                          self.select_metric, self.select_device,
                                                          compact=False, on_scroll=self._scroll_device_grid,
                                                          metric_selectable=False, on_layout=self._schedule_device_grid_fit)
                self.device_cards[device_id].bind('<Configure>', self._schedule_device_grid_fit, add='+')
            card = self.device_cards[device_id]
            self.tiles_frame.rowconfigure(index // 3, weight=1, uniform='devices')
            card.grid(row=index // 3, column=index % 3, sticky='nsew', padx=3, pady=1)
            metric = next((key for device, key in self.selected_tiles if device == device_id), None)
            card.update_record(record, device_id in self.api_current_ids, metric, available=available)
        self._schedule_device_grid_fit()
        self.api_detail()

    def select_device(self, device_id):
        if device_id not in self.api_records:
            return
        self.selected_device = device_id
        self.api_detail()

    def select_metric(self, device_id, metric):
        record = self.api_records.get(device_id)
        if not record or metric not in record.get('metrics', {}):
            return
        self.selected_device = device_id
        tile = (device_id, metric)
        if tile in self.selected_tiles:
            self.selected_tiles.remove(tile)
        elif (self.selected_tiles and len(self.selected_tiles) < 2 and metric == self.selected_metric and
              device_id in self.api_charts.TURBINES and
              all(existing in self.api_charts.TURBINES for existing, _ in self.selected_tiles)):
            self.selected_tiles.add(tile)
        else:
            self.selected_tiles = {tile}
        self._update_chart_selection()
        for key, card in self.device_cards.items():
            selected = next((value for device, value in self.selected_tiles if device == key), None)
            record = self.api_records.get(key)
            if record is not None:
                card.update_record(record, key in self.api_current_ids, selected)
        self.api_detail()

    def _update_chart_selection(self):
        if not self.selected_tiles:
            self.selected_metric = None
            self.api_charts.select_plots((), None)
            return
        self.selected_metric = next(iter(self.selected_tiles))[1]
        devices = tuple(sorted((device for device, _ in self.selected_tiles), key=device_sort_key))
        self.api_charts.select_plots(devices, self.selected_metric)

    def api_detail(self):
        self.json_panel.update_records(self.api_records, self.api_current_ids)
        card = self.json_panel.cards.get(self.selected_device)
        self.api_json = card.text if card is not None else None

    def _mqtt_page(self, page):
        ttk.Label(page, text='Symulacja i połączenie', style='Metric.TLabel').pack(anchor='w')
        ttk.Label(page, text='Steruj generowaniem danych i skonfiguruj połączenie z brokerem MQTT.',
                  style='Muted.TLabel').pack(anchor='w', pady=(2, 3))
        controls = ttk.LabelFrame(page, text='Generowanie danych symulowanych', padding=8)
        controls.pack(fill='x', pady=(4, 8))
        ttk.Button(controls, text='Jeden krok', command=self.step).pack(side='left')
        self.run_button = ttk.Button(controls, text='▶▶  Start automatyczny', style='Accent.TButton', command=self.toggle_run)
        self.run_button.pack(side='left', padx=6)
        self.delay = tk.StringVar(value='1 s')
        ttk.Combobox(controls, textvariable=self.delay, values=['0,5 s', '1 s', '2 s', '5 s'], state='readonly', width=6).pack(side='left')
        ttk.Button(controls, text='Reset symulacji', command=self.reset).pack(side='left', padx=6)
        ttk.Button(controls, text='Zapisz wyniki…', command=self.save).pack(side='left')
        self.status = tk.StringVar(value='Dane są generowane przez symulator.')
        ttk.Label(page, textvariable=self.status, style='Muted.TLabel', wraplength=1100).pack(anchor='w', pady=(0, 5))
        body = ttk.Frame(page)
        body.pack(fill='both', expand=True)
        side = ttk.Frame(body, style='Surface.TFrame', padding=(16, 14, 16, 14), width=300)
        side.pack(side='right', fill='y', padx=(12, 0))
        side.pack_propagate(False)
        form = ttk.LabelFrame(body, text='Konfiguracja brokera MQTT', padding=12)
        form.pack(side='left', fill='both', expand=True, anchor='nw')
        self.mqtt_host = tk.StringVar()
        self.mqtt_port = tk.StringVar(value='8883')
        self.mqtt_tls = tk.BooleanVar(value=True)
        self.mqtt_ca = tk.StringVar()
        self.mqtt_cert = tk.StringVar()
        self.mqtt_key = tk.StringVar()
        self.mqtt_username = tk.StringVar()
        self.mqtt_password = tk.StringVar()
        if self.broker:
            self.mqtt_host.set('127.0.0.1')
            self.mqtt_port.set(str(self.broker.port))
            self.mqtt_tls.set(True)
            self.mqtt_ca.set(str(TLS_DIR / 'localhost.crt'))
            self.mqtt_username.set(self.broker.username)
        for row, label, var, hidden in [
            (0, 'Adres brokera', self.mqtt_host, False),
            (1, 'Port', self.mqtt_port, False),
            (6, 'Użytkownik (opcjonalnie)', self.mqtt_username, False),
            (7, 'Hasło (opcjonalnie)', self.mqtt_password, True),
        ]:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=4)
            entry = ttk.Entry(form, textvariable=var, show='•' if hidden else '', width=58)
            entry.grid(row=row, column=1, sticky='ew', pady=4)
            if hidden:
                self.mqtt_password_entry = entry
        self.mqtt_show_password = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text='Pokaż hasło', variable=self.mqtt_show_password,
                        command=lambda: self.mqtt_password_entry.configure(show='' if self.mqtt_show_password.get() else '•')).grid(row=7, column=2, padx=(8, 0), sticky='w')
        ttk.Checkbutton(form, text='Używaj TLS (weryfikacja certyfikatu i nazwy serwera)', variable=self.mqtt_tls).grid(row=2, column=1, sticky='w', pady=4)
        for row, label, var in [
            (3, 'Certyfikat CA (opcjonalnie)', self.mqtt_ca),
            (4, 'Certyfikat klienta (opcjonalnie)', self.mqtt_cert),
            (5, 'Klucz klienta (opcjonalnie)', self.mqtt_key),
        ]:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=4)
            ttk.Entry(form, textvariable=var, width=58).grid(row=row, column=1, sticky='ew', pady=4)
            ttk.Button(form, text='Wybierz…', command=lambda v=var: self.choose_mqtt_file(v)).grid(row=row, column=2, padx=(8, 0), pady=4)
        form.columnconfigure(1, weight=1)
        ttk.Label(side, text='Połączenie', style='SurfaceTitle.TLabel').pack(anchor='w', pady=(0, 4))
        ttk.Label(side, text='Stan brokera i wysyłki', style='SurfaceMuted.TLabel').pack(anchor='w', pady=(0, 12))
        actions = ttk.Frame(side, style='Surface.TFrame')
        actions.pack(fill='x', pady=(0, 8))
        self.mqtt_connect_button = ttk.Button(actions, text='Połącz', style='Accent.TButton', command=self.connect_mqtt)
        self.mqtt_connect_button.pack(side='left', padx=(0, 6))
        self.mqtt_disconnect_button = ttk.Button(actions, text='Rozłącz', command=self.disconnect_mqtt, state='disabled')
        self.mqtt_disconnect_button.pack(side='left')
        self.mqtt_status = tk.StringVar(value='Rozłączono. Podaj konfigurację i kliknij „Połącz”.')
        self.broker_status = tk.StringVar(value='Uruchamianie lokalnego brokera…' if self.broker else '')
        ttk.Label(side, textvariable=self.broker_status, style='SurfaceMuted.TLabel', wraplength=265).pack(anchor='w', pady=(6, 0))
        ttk.Label(side, textvariable=self.mqtt_status, style='Surface.TLabel', wraplength=265, justify='left').pack(anchor='w', pady=(10, 6))
        self.mqtt_delivery = tk.StringVar(value='Wysyłka rozpocznie się przy kolejnym kroku po połączeniu.')
        ttk.Label(side, textvariable=self.mqtt_delivery, style='SurfaceMuted.TLabel', wraplength=265, justify='left').pack(anchor='w', pady=(0, 8))
        self.mqtt_ack = tk.StringVar(value='Zarejestrowane potwierdzenia brokera: 0; odrzucone: 0 (liczniki orientacyjne).')
        ttk.Label(side, textvariable=self.mqtt_ack, style='SurfaceMuted.TLabel', wraplength=265, justify='left').pack(anchor='w', pady=(4, 8))
        self.mqtt_rejection = tk.StringVar(value='Odrzucenia przez broker: brak zarejestrowanych.')
        ttk.Label(side, textvariable=self.mqtt_rejection, style='Surface.TLabel', wraplength=265,
                  foreground='#a32424', justify='left').pack(anchor='w', pady=(4, 0))

    def choose_mqtt_file(self, variable):
        path = filedialog.askopenfilename(title='Wybierz plik certyfikatu lub klucza', parent=self)
        if path:
            variable.set(path)

    def connect_mqtt(self):
        try:
            config = MQTTConfig(
                host=self.mqtt_host.get().strip(), port=int(self.mqtt_port.get().strip()),
                tls=self.mqtt_tls.get(), ca_file=self.mqtt_ca.get().strip(),
                cert_file=self.mqtt_cert.get().strip(), key_file=self.mqtt_key.get().strip(),
                username=self.mqtt_username.get(), password=self.mqtt_password.get())
            self.mqtt.connect(config)
        except (ValueError, OSError, RuntimeError) as exc:
            self.mqtt_status.set(f'Nie udało się rozpocząć połączenia: {exc}')
            return
        self.mqtt_active = True
        self.mqtt_connect_button.configure(state='disabled')
        self.mqtt_disconnect_button.configure(state='normal')
        self.mqtt_status.set('Łączenie z brokerem…')

    def disconnect_mqtt(self):
        self.mqtt.disconnect()
        self.mqtt_active = False
        self.mqtt_connect_button.configure(state='normal')
        self.mqtt_disconnect_button.configure(state='disabled')
        self.mqtt_status.set('Rozłączono. Połącz ponownie, aby wznowić wysyłanie.')

    def poll_mqtt(self):
        if self.broker:
            try:
                while True:
                    kind, message = self.broker.events.get_nowait()
                    self.broker_status.set(message)
                    if kind == 'ready':
                        self.api_bridge.start('127.0.0.1', self.broker.port,
                                              self.broker.username, self.broker.password)
                    elif kind == 'error':
                        self.api_bridge.fail(message)
                    if kind == 'ready' and not self.mqtt_active and self.mqtt_host.get() == '127.0.0.1' and self.mqtt_port.get() == str(self.broker.port):
                        self.mqtt_password.set(self.broker.password)
                        self.connect_mqtt()
            except Empty:
                pass
        try:
            while True:
                event = self.mqtt.events.get_nowait()
                kind = event.get('type')
                if kind == 'delivered':
                    self.mqtt_delivered += 1
                elif kind == 'rejected':
                    self.mqtt_rejected += 1
                    self.mqtt_rejection.set('Ostatnie odrzucenie: ' + event.get('message', 'Broker odrzucił wiadomość.'))
                else:
                    self.mqtt_status.set(event.get('message', 'Zmiana stanu MQTT.'))
        except Empty:
            pass
        self.mqtt_ack.set(f'Zarejestrowane potwierdzenia brokera: {self.mqtt_delivered}; odrzucone: {self.mqtt_rejected} (liczniki orientacyjne).')
        self.mqtt_connect_button.configure(state='disabled' if self.mqtt_active else 'normal')
        self.mqtt_disconnect_button.configure(state='normal' if self.mqtt_active else 'disabled')
        self.mqtt_timer = self.after(250, self.poll_mqtt)

    # Nazwy i jednostki są prezentacyjne; surowe klucze pozostają w eksporcie.
    FIELDS = [
        ('timestamp', 'Czas symulacji', ''),
        ('operating_state', 'Stan pracy', ''),
        ('wind_speed_ms', 'Prędkość wiatru', 'm/s'),
        ('wind_direction_deg', 'Kierunek wiatru', '°'),
        ('ambient_temp_c', 'Temperatura otoczenia', '°C'),
        ('pressure_hpa', 'Ciśnienie atmosferyczne', 'hPa'),
        ('rotor_rpm', 'Obroty wirnika', 'obr./min'),
        ('generator_rpm', 'Obroty generatora', 'obr./min'),
        ('pitch_deg', 'Kąt łopat', '°'),
        ('yaw_deg', 'Kierunek gondoli', '°'),
        ('active_power_kw', 'Moc czynna', 'kW'),
        ('reactive_power_kvar', 'Moc bierna', 'kvar'),
        ('voltage_v', 'Napięcie międzyfazowe AC', 'V'),
        ('current_a', 'Natężenie', 'A'),
        ('frequency_hz', 'Częstotliwość sieci', 'Hz'),
        ('power_factor', 'Współczynnik mocy', ''),
        ('load_pct', 'Obciążenie znamionowe', '%'),
        ('energy_kwh', 'Energia narastająco', 'kWh'),
        ('vibration_mm_s', 'Drgania', 'mm/s'),
        ('gearbox_temp_c', 'Temperatura przekładni', '°C'),
        ('generator_temp_c', 'Temperatura generatora', '°C'),
        ('bearing_temp_c', 'Temperatura łożyska', '°C'),
        ('availability_pct', 'Dostępność w modelu', '%'),
        ('alarms', 'Alarmy modelu', ''),
        ('anomaly_score', 'Wynik anomalii (heurystyka)', ''),
    ]

    def record_event(self, event):
        self.events.append(event)
        if len(self.events) > 1000:
            self.events.pop(0)
            self.events_dropped += 1
        kind = event.get('event')
        if kind in ('anomaly', 'connection'):
            # Brak łączności jest incydentem, a jej odzyskanie jego zakończeniem.
            active = event['value'] if kind == 'anomaly' else not event['value']
            simulation_time = self.latest.get(event['turbine'], {}).get('timestamp')
            self.record_incident('anomalia' if kind == 'anomaly' else 'utrata_lacznosci',
                                 'symulacja', event['turbine'], 'poczatek' if active else 'koniec',
                                 czas_symulacji=simulation_time, krok=event['tick'])

    def record_incident(self, rodzaj, zrodlo, urzadzenie, stan, **details):
        """Zapis nie powinien przerywać symulacji przy błędzie pliku."""
        try:
            zapisz_zdarzenie(rodzaj, zrodlo, urzadzenie, stan, **details)
        except (OSError, ValueError) as exc:
            if not self.incident_log_error:
                messagebox.showwarning('Błąd rejestru zdarzeń',
                    'Nie udało się zapisać zdarzenia do pliku. Sprawdź dostęp do folderu '
                    f'Raporty/Incydenty.\n\nSzczegóły: {exc}', parent=self)
            self.incident_log_error = True
            return False
        self.incident_log_error = False
        return True

    def record_api_anomalies(self, records):
        """Rejestruj przejścia flagi API, bez wnioskowania o brakującym stanie."""
        for item in records:
            active = item.get('is_anomaly')
            if type(active) is not bool:
                continue
            device = item['device_id']
            source_time = item.get('timestamp')
            if not isinstance(source_time, str) or not source_time.strip():
                source_time = None
            previous = self.api_anomaly_state.get(device)
            simulation = item.get('simulation')
            origin = 'symulacja_api' if isinstance(simulation, dict) and simulation.get('simulated') is True else 'api'
            if active and previous is not True:
                if self.record_incident('anomalia', origin, device, 'poczatek',
                                        czas_zrodla=source_time):
                    self.api_anomaly_state[device] = True
            elif not active and previous is True:
                if self.record_incident('anomalia', origin, device, 'koniec',
                                        czas_zrodla=source_time):
                    self.api_anomaly_state[device] = False
            elif previous is None:
                self.api_anomaly_state[device] = False

    def step(self):
        records = self.farm.step()
        if self.mqtt.is_connected:
            messages = [msg for record in records for msg in record.get('messages', [])]
            accepted = sum(self.mqtt.publish(msg['topic'], msg['payload']) for msg in messages)
            rejected = len(messages) - accepted
            self.mqtt_delivery.set(f'Krok {self.farm.tick}: przyjęto do wysłania {accepted}/{len(messages)} wiadomości JSON; nieprzyjęte: {rejected}.')
        elif self.mqtt_active:
            self.mqtt_delivery.set(f'Krok {self.farm.tick}: brak połączenia z brokerem; nowych wiadomości nie wysłano ani nie zakolejkowano.')
        if len(self.farm.history) > 500:
            self.farm.history.pop(0)
        self.latest = {r['turbine'].split('-')[-1]: r for r in records}
        self.status.set(f'Wykonano krok {self.farm.tick}. Odczyty i komunikaty są symulowane. Historia: ostatnie 500 kroków.')

    def toggle_run(self):
        if self.running:
            self.stop()
        else:
            self.running = True
            self.run_button.configure(text='⏸  Zatrzymaj')
            self.auto_step()

    def auto_step(self):
        if not self.running:
            return
        self.step()
        milliseconds = {'0,5 s': 500, '1 s': 1000, '2 s': 2000, '5 s': 5000}.get(self.delay.get(), 1000)
        self.timer = self.after(milliseconds, self.auto_step)

    def stop(self):
        self.running = False
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.run_button.configure(text='▶▶  Start automatyczny')

    def reset(self):
        self.stop()
        # Reset kończy aktualnie wymuszone zdarzenia modelu; dziennik pozostaje trwały.
        for turbine in self.farm.turbines:
            for kind, active in (('anomaly', turbine['anomaly']), ('connection', not turbine['connected'])):
                if active:
                    self.record_event({'tick': self.farm.tick, 'turbine': turbine['id'],
                                       'event': kind, 'value': kind == 'connection'})
        self.farm.reset()
        self.latest.clear()
        self.events.clear()
        self.events_dropped = 0
        self.step()
        self.status.set('Zresetowano farmę i wygenerowano pierwszy odczyt.')

    def save(self):
        path = filedialog.asksaveasfilename(title='Zapisz wyniki symulacji', defaultextension='.json', filetypes=[('JSON — pełne dane', '*.json'), ('CSV — odczyty', '*.csv')])
        if not path:
            return
        try:
            if path.lower().endswith('.csv'):
                with open(path, 'w', encoding='utf-8-sig', newline='') as stream:
                    fields = ['tick', 'turbine', 'connected', 'anomaly', 'state', 'manual_fields'] + [key for key, _, _ in self.FIELDS]
                    fields = list(dict.fromkeys(fields))
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader()
                    for batch in self.farm.history:
                        for record in batch:
                            writer.writerow({k: (', '.join(record[k]) if isinstance(record.get(k), list) else record.get(k)) for k in writer.fieldnames})
            else:
                with open(path, 'w', encoding='utf-8') as stream:
                    json.dump({'opis': 'Dane symulowane. Przy braku łączności odczyty opisują wewnętrzny stan modelu, nie pomiary odebrane z turbiny.', 'kroki': self.farm.tick, 'limit_historii_krokow': 500, 'limit_zdarzen': 1000, 'aktywne_nadpisania': {t['id']: self.farm.get_manual_values(t['id']) for t in self.farm.turbines if self.farm.get_manual_values(t['id'])}, 'pominiete_starsze_zdarzenia': self.events_dropped, 'zdarzenia': self.events, 'odczyty': self.farm.history}, stream, ensure_ascii=False, indent=2)
            self.status.set(f'Zapisano wyniki: {path}')
        except (OSError, ValueError) as exc:
            messagebox.showerror('Nie udało się zapisać', str(exc), parent=self)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.stop()
        if self.mqtt_timer is not None:
            self.after_cancel(self.mqtt_timer)
        self.mqtt.disconnect()
        if self.local_simulator:
            self.local_simulator.stop()
        if self.api_bridge:
            self.api_bridge.stop()
        if self.broker:
            self.broker.stop()
        for timer in (self.api_timer, self.api_poll_timer, self._device_fit_pending,
                      self._device_fit_settle, self._device_watch_timer):
            if timer is not None:
                self.after_cancel(timer)
        self.telemetry_worker.stop()
        self.finish_close()

    def finish_close(self):
        self.check_telemetry_errors()
        if self.telemetry_worker.is_alive() or any(worker.is_alive() for worker in self.retired_telemetry_workers):
            self.after(50, self.finish_close)
            return
        self.check_telemetry_errors()
        if self.telemetry_error:
            messagebox.showwarning('Błąd raportu telemetrycznego',
                                   'Raport może być niepełny.\n\n' + str(self.telemetry_error), parent=self)
        self.update_idletasks()
        self.destroy()


def main():
    EcoWindApp(broker=LocalBroker(), local_simulator=LocalSimulatorManager()).mainloop()


if __name__ == '__main__':
    main()
