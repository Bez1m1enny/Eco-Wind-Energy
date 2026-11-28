"""Interaktywne, lokalne laboratorium Eco-Wind. Python 3 + tkinter."""
import csv
import json
from queue import Empty, Queue
import threading
import time

from telemetry_api import fetch_telemetry, load_archived_telemetry
from api_charts import ComparisonChart, SubstationChart
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from engine import Farm
from mqtt_sender import MQTTConfig, MQTTTransport
from rejestr_zdarzen.logger import zapisz_zdarzenie
from rejestr_zdarzen.telemetria_incydentow import IncidentTelemetryManager
from rejestr_zdarzen.pracownik_telemetrii import IncidentTelemetryWorker


class EcoWindApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Eco-Wind · symulator telemetrii farmy')
        self.geometry('1400x850')
        self.minsize(1000, 720)
        self.farm = Farm(count=40, seed=123)
        self.running = False
        self.timer = None
        self.latest = {}
        self.events = []
        self.events_dropped = 0
        self.mqtt = MQTTTransport()
        self.mqtt_active = False
        self.mqtt_timer = None
        self.mqtt_delivered = 0
        self.mqtt_rejected = 0
        self.api_results = Queue()
        self.api_busy = False
        self.api_scheduled_pending = False
        self.api_manual_pending = False
        self.api_records = {item['device_id']: item for item in load_archived_telemetry()}
        self.api_current_ids = set()
        self.api_last_time = None
        self.api_timer = None
        self.api_poll_timer = None
        self.api_anomaly_state = {}
        self.incident_log_error = False
        self.telemetry_worker = IncidentTelemetryWorker(IncidentTelemetryManager())
        self.telemetry_error = None
        self.closing = False
        self._build()
        self.api_refresh_table()
        self.step()  # Przygotuj początkowy krok symulacji MQTT.
        self.poll_mqtt()
        self.api_request()
        self.api_next = time.monotonic() + 1
        self.schedule_api()
        self.poll_api()
        self.protocol('WM_DELETE_WINDOW', self.close)

    def _build(self):
        style = ttk.Style(self)
        if 'clam' in style.theme_names():
            style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10))
        style.configure('Title.TLabel', font=('Segoe UI', 18, 'bold'), foreground='#113e40')
        style.configure('Metric.TLabel', font=('Segoe UI', 11, 'bold'))
        style.configure('Treeview', rowheight=25)
        style.configure('Treeview.Heading', font=('Segoe UI', 10, 'bold'))
        style.configure('Accent.TButton', font=('Segoe UI', 10, 'bold'))
        top = ttk.Frame(self, padding=(18, 12, 18, 5))
        top.pack(fill='x')
        ttk.Label(top, text='Eco-Wind  /  symulator telemetrii', style='Title.TLabel').pack(anchor='w')
        ttk.Label(top, text='Dane z API i symulacja telemetrii dla MQTT').pack(anchor='w', pady=(2, 0))
        self.api_anomaly_summary = tk.StringVar(value='Anomalie API: oczekiwanie na dane.')
        self.api_anomaly_label = ttk.Label(top, textvariable=self.api_anomaly_summary,
                                           foreground='#775500', wraplength=1250)
        self.api_anomaly_label.pack(anchor='w', pady=(5, 0))
        self.telemetry_status = tk.StringVar(value='')
        ttk.Label(top, textvariable=self.telemetry_status, foreground='#a32424',
                  wraplength=1250).pack(anchor='w')
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True, padx=18, pady=(6, 12))
        api_page = ttk.Frame(self.notebook, padding=10)
        mqtt_page = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(api_page, text='Telemetria API')
        self.notebook.add(mqtt_page, text='Połączenie MQTT')
        self._api_page(api_page)
        self.api_charts.seed_devices(self.api_records.values())
        self.substation_chart.seed_devices(self.api_records.values())
        self._mqtt_page(mqtt_page)

    def _api_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 8))
        ttk.Button(toolbar, text='Odśwież', command=self.api_request).pack(side='left')
        self.api_status = tk.StringVar(value='Dane archiwalne • oczekiwanie na odpowiedź serwera' if self.api_records else 'Brak danych • oczekiwanie na odpowiedź serwera')
        ttk.Label(toolbar, textvariable=self.api_status, wraplength=1050).pack(side='left', padx=12)
        split = ttk.Panedwindow(page, orient='horizontal')
        split.pack(fill='both', expand=True)
        left, right = ttk.Frame(split), ttk.Frame(split)
        split.add(left, weight=3)
        split.add(right, weight=2)
        table_frame = ttk.Frame(left)
        table_frame.pack(fill='x')
        self.api_table = ttk.Treeview(table_frame, columns=('name', 'freshness', 'mode', 'anomaly', 'timestamp'), show='headings', selectmode='browse', height=3)
        for key, title, width in [('name', 'Urządzenie', 280), ('freshness', 'Dane', 100), ('mode', 'Tryb pracy', 110), ('anomaly', 'Anomalia', 90), ('timestamp', 'Czas pomiaru', 200)]:
            self.api_table.heading(key, text=title)
            self.api_table.column(key, width=width)
        bar = ttk.Scrollbar(table_frame, orient='vertical', command=self.api_table.yview)
        self.api_table.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        self.api_table.pack(fill='x', expand=True)
        self.api_table.bind('<<TreeviewSelect>>', self.api_detail)
        charts_frame = ttk.Frame(left)
        charts_frame.pack(fill='both', expand=True)
        charts_frame.columnconfigure(0, weight=1)
        charts_frame.rowconfigure((0, 1), weight=1, uniform='charts')
        self.api_charts = ComparisonChart(charts_frame, padding=(0, 2, 4, 0))
        self.api_charts.grid(row=0, column=0, sticky='nsew')
        self.substation_chart = SubstationChart(charts_frame, padding=(0, 2, 4, 0))
        self.substation_chart.grid(row=1, column=0, sticky='nsew')
        ttk.Label(right, text='Parametry urządzenia', style='Metric.TLabel').pack(anchor='w')
        metrics_frame = ttk.Frame(right)
        metrics_frame.pack(fill='both', expand=True)
        self.api_metrics = ttk.Treeview(metrics_frame, columns=('name', 'value'), show='headings', height=8)
        self.api_metrics.heading('name', text='Parametr')
        self.api_metrics.heading('value', text='Wartość')
        metrics_scroll = ttk.Scrollbar(metrics_frame, orient='vertical', command=self.api_metrics.yview)
        self.api_metrics.configure(yscrollcommand=metrics_scroll.set)
        metrics_scroll.pack(side='right', fill='y')
        self.api_metrics.pack(fill='both', expand=True)
        ttk.Label(right, text='Dane urządzenia • JSON', style='Metric.TLabel').pack(anchor='w', pady=(8, 0))
        self.api_json = tk.Text(right, height=10, wrap='word', state='disabled')
        self.api_json.pack(fill='both', expand=True)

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
                self.api_results.put((fetch_telemetry(), None))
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
        try:
            payload, error = self.api_results.get_nowait()
        except Empty:
            pass
        else:
            self.api_busy = False
            if error is not None:
                self.telemetry_worker.record_error(error)
                self.update_api_anomaly_summary(None)
                self.api_charts.mark_unavailable()
                self.substation_chart.mark_unavailable()
                self.api_current_ids = set()
                last = self.api_last_time or 'brak'
                self.api_status.set(f'Dane archiwalne • ostatni zestaw: {last} • {error}' if self.api_records else f'Brak danych • {error}')
            else:
                self.telemetry_worker.submit(payload)
                self.update_api_anomaly_summary(payload['data'])
                self.record_api_anomalies(payload['data'])
                self.api_charts.update_records(payload['data'])
                self.substation_chart.update_records(payload['data'])
                self.api_current_ids = {item['device_id'] for item in payload['data']}
                self.api_records.update({item['device_id']: item for item in payload['data']})
                self.api_last_time = str(payload.get('generated_at') or 'brak')
                if self.api_current_ids:
                    self.api_status.set(f'Ostatni zestaw: {self.api_last_time} • aktualne: {len(self.api_current_ids)} • archiwalne: {len(self.api_records) - len(self.api_current_ids)}')
                elif self.api_records:
                    self.api_status.set(f'Serwer nie zwrócił urządzeń • pokazano dane archiwalne • {self.api_last_time}')
                else:
                    self.api_status.set(f'Brak urządzeń • {self.api_last_time}')
            self.api_refresh_table()
            if self.api_manual_pending:
                self.api_manual_pending = False
                self.api_request()
            elif self.api_scheduled_pending:
                self.api_scheduled_pending = False
                self.api_request(scheduled=True)
        self.check_telemetry_errors()
        self.api_poll_timer = self.after(50, self.poll_api)

    def check_telemetry_errors(self):
        try:
            while True:
                self.telemetry_error = self.telemetry_worker.errors.get_nowait()
        except Empty:
            pass
        if self.telemetry_error:
            self.telemetry_status.set('Błąd zapisu raportu telemetrycznego — raport może być niepełny. '
                                      + str(self.telemetry_error))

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
            if affected:
                names = [str(item.get('device_name') or item['device_id']) for item in affected[:3]]
                remainder = f' i {len(affected) - 3} innych' if len(affected) > 3 else ''
                message = f"Anomalia API: {len(affected)} urządzeń — {', '.join(names)}{remainder}."
                color = '#a32424'
            elif unknown:
                message = 'Anomalie API: brak potwierdzonych anomalii w otrzymanych danych.'
                color = '#775500'
            else:
                message = 'Anomalie API: brak anomalii w ostatnio otrzymanych danych.'
                color = '#23663b'
            if unknown:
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
        self.api_anomaly_summary.set(message)
        self.api_anomaly_label.configure(foreground=color)

    def api_refresh_table(self):
        selected = self.api_table.selection()
        self.api_table.delete(*self.api_table.get_children())
        for device_id, item in self.api_records.items():
            anomaly = item.get('is_anomaly')
            freshness = 'Aktualny' if device_id in self.api_current_ids else 'Archiwalny'
            self.api_table.insert('', 'end', iid=device_id, values=(item.get('device_name', device_id), freshness, item.get('operation_mode', '—'), 'Tak' if anomaly is True else 'Nie' if anomaly is False else '—', item.get('timestamp', '—')))
        choice = selected[0] if selected and selected[0] in self.api_records else next(iter(self.api_records), None)
        if choice:
            self.api_table.selection_set(choice)
        self.api_detail()

    def api_detail(self, event=None):
        selection = self.api_table.selection()
        record = self.api_records.get(selection[0], {}) if selection else {}
        labels = {
            'wind_speed_m_s': 'Prędkość wiatru (m/s)', 'rotor_rpm': 'Obroty wirnika (obr./min)',
            'active_power_mw': 'Moc czynna (MW)', 'blade_pitch_deg': 'Kąt łopat (°)',
            'gearbox_oil_temp_c': 'Temperatura oleju przekładni (°C)',
            'tinyml_quantized_int8_anomaly_score': 'Wynik anomalii TinyML',
            'raw_vibration_suppressed_for_bandwidth': 'Surowe drgania pominięte',
            'grid_breaker_status': 'Stan wyłącznika sieciowego',
            'cabinet_door_open': 'Otwarte drzwi szafy',
            'total_farm_power_mw': 'Moc farmy (MW)', 'connected_turbines_online': 'Turbiny online',
            'radio_link_utilization_kbps': 'Wykorzystanie łącza (kb/s)',
            'peer_connection_attempts_min': 'Próby połączenia (1/min)',
        }
        self.api_metrics.delete(*self.api_metrics.get_children())
        if record:
            mode = record.get('operation_mode')
            anomaly = record.get('is_anomaly')
            self.api_metrics.insert('', 'end', values=('Tryb pracy', mode if mode is not None else '—'))
            self.api_metrics.insert('', 'end', values=('Anomalia', 'Tak' if anomaly is True else 'Nie' if anomaly is False else '—'))
        for key, value in record.get('metrics', {}).items():
            display = '—' if value is None else 'Tak' if value is True else 'Nie' if value is False else str(value)
            self.api_metrics.insert('', 'end', values=(labels.get(key, key), display))
        self.api_json.configure(state='normal')
        self.api_json.delete('1.0', 'end')
        self.api_json.insert('1.0', json.dumps(record, ensure_ascii=False, indent=2))
        self.api_json.configure(state='disabled')

    def _mqtt_page(self, page):
        ttk.Label(page, text='Wysyłka symulowanej telemetrii do MQTT', style='Metric.TLabel').pack(anchor='w')
        controls = ttk.LabelFrame(page, text='Generowanie danych symulowanych', padding=8)
        controls.pack(fill='x', pady=(6, 8))
        ttk.Button(controls, text='Jeden krok', command=self.step).pack(side='left')
        self.run_button = ttk.Button(controls, text='▶▶  Start automatyczny', command=self.toggle_run)
        self.run_button.pack(side='left', padx=6)
        self.delay = tk.StringVar(value='1 s')
        ttk.Combobox(controls, textvariable=self.delay, values=['0,5 s', '1 s', '2 s', '5 s'], state='readonly', width=6).pack(side='left')
        ttk.Button(controls, text='Reset symulacji', command=self.reset).pack(side='left', padx=6)
        ttk.Button(controls, text='Zapisz wyniki…', command=self.save).pack(side='left')
        self.status = tk.StringVar(value='Dane są generowane przez symulator.')
        ttk.Label(page, textvariable=self.status, wraplength=1100).pack(anchor='w', pady=(0, 6))
        form = ttk.LabelFrame(page, text='Broker MQTT', padding=12)
        form.pack(fill='x', anchor='nw')
        self.mqtt_host = tk.StringVar()
        self.mqtt_port = tk.StringVar(value='8883')
        self.mqtt_tls = tk.BooleanVar(value=True)
        self.mqtt_ca = tk.StringVar()
        self.mqtt_cert = tk.StringVar()
        self.mqtt_key = tk.StringVar()
        self.mqtt_username = tk.StringVar()
        self.mqtt_password = tk.StringVar()
        for row, label, var, hidden in [
            (0, 'Adres brokera', self.mqtt_host, False),
            (1, 'Port', self.mqtt_port, False),
            (6, 'Użytkownik (opcjonalnie)', self.mqtt_username, False),
            (7, 'Hasło (opcjonalnie)', self.mqtt_password, True),
        ]:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=4)
            ttk.Entry(form, textvariable=var, show='•' if hidden else '', width=58).grid(row=row, column=1, sticky='ew', pady=4)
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
        actions = ttk.Frame(page)
        actions.pack(fill='x')
        self.mqtt_connect_button = ttk.Button(actions, text='Połącz', style='Accent.TButton', command=self.connect_mqtt)
        self.mqtt_connect_button.pack(side='left', padx=(0, 6))
        self.mqtt_disconnect_button = ttk.Button(actions, text='Rozłącz', command=self.disconnect_mqtt, state='disabled')
        self.mqtt_disconnect_button.pack(side='left')
        self.mqtt_status = tk.StringVar(value='Rozłączono. Podaj konfigurację i kliknij „Połącz”.')
        ttk.Label(page, textvariable=self.mqtt_status, wraplength=1100).pack(anchor='w', pady=(12, 4))
        self.mqtt_delivery = tk.StringVar(value='Wysyłka rozpocznie się przy kolejnym kroku po połączeniu.')
        ttk.Label(page, textvariable=self.mqtt_delivery, wraplength=1100).pack(anchor='w')
        self.mqtt_ack = tk.StringVar(value='Zarejestrowane potwierdzenia brokera: 0; odrzucone: 0 (liczniki orientacyjne).')
        ttk.Label(page, textvariable=self.mqtt_ack, wraplength=1100).pack(anchor='w', pady=(4, 0))
        self.mqtt_rejection = tk.StringVar(value='Odrzucenia przez broker: brak zarejestrowanych.')
        ttk.Label(page, textvariable=self.mqtt_rejection, wraplength=1100, foreground='#a32424').pack(anchor='w', pady=(4, 0))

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
                    f'rejestr_zdarzen.\n\nSzczegóły: {exc}', parent=self)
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
            if active and previous is not True:
                if self.record_incident('anomalia', 'api', device, 'poczatek',
                                        czas_zrodla=source_time):
                    self.api_anomaly_state[device] = True
            elif not active and previous is True:
                if self.record_incident('anomalia', 'api', device, 'koniec',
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
        for timer in (self.api_timer, self.api_poll_timer):
            if timer is not None:
                self.after_cancel(timer)
        self.telemetry_worker.stop()
        self.finish_close()

    def finish_close(self):
        self.check_telemetry_errors()
        if self.telemetry_worker.is_alive():
            self.after(50, self.finish_close)
            return
        self.check_telemetry_errors()
        if self.telemetry_error:
            messagebox.showwarning('Błąd raportu telemetrycznego',
                                   'Raport może być niepełny.\n\n' + str(self.telemetry_error), parent=self)
        self.update_idletasks()
        self.destroy()


def main():
    EcoWindApp().mainloop()


if __name__ == '__main__':
    main()
