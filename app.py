"""Interaktywne, lokalne laboratorium Eco-Wind. Python 3 + tkinter."""
import csv
import json
from queue import Empty, Queue
import threading
import time

from telemetry_api import fetch_telemetry
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from engine import Farm
from mqtt_sender import MQTTConfig, MQTTTransport


class EcoWindApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Eco-Wind · symulator telemetrii farmy')
        self.geometry('1400x850')
        self.minsize(1000, 650)
        self.farm = Farm(count=40, seed=123)
        self.running = False
        self.timer = None
        self.latest = {}
        self.events = []
        self.events_dropped = 0
        self.selected = '01'
        self.mqtt = MQTTTransport()
        self.mqtt_active = False
        self.mqtt_timer = None
        self.mqtt_delivered = 0
        self.mqtt_rejected = 0
        self.api_results = Queue()
        self.api_busy = False
        self.api_records = {}
        self.api_last_time = None
        self.api_timer = None
        self.api_poll_timer = None
        self._build()
        self.step()  # Pierwszy komplet jest widoczny od razu po uruchomieniu.
        self.poll_mqtt()
        self.api_request()
        self.api_next = time.monotonic() + 10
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
        ttk.Label(top, text='DANE SYMULOWANE • 40 turbin • model edukacyjny, bez połączenia z urządzeniami').pack(anchor='w', pady=(2, 0))
        self.stats = ttk.Label(top, style='Metric.TLabel')
        self.stats.pack(anchor='w', pady=(9, 0))
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True, padx=18, pady=(6, 12))
        farm_page = ttk.Frame(self.notebook, padding=10)
        manual_page = ttk.Frame(self.notebook, padding=10)
        mqtt_page = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(farm_page, text='Telemetria farmy')
        self.notebook.add(manual_page, text='Ręczna zmiana danych')
        self.notebook.add(mqtt_page, text='Połączenie MQTT')
        api_page = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(api_page, text='Telemetria API')
        self._api_page(api_page)
        self._farm_page(farm_page)
        self._manual_page(manual_page)
        self._mqtt_page(mqtt_page)

    def _api_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 8))
        ttk.Button(toolbar, text='Odśwież', command=self.api_request).pack(side='left')
        self.api_status = tk.StringVar(value='Pobieranie danych…')
        ttk.Label(toolbar, textvariable=self.api_status, wraplength=1050).pack(side='left', padx=12)
        split = ttk.Panedwindow(page, orient='horizontal')
        split.pack(fill='both', expand=True)
        left, right = ttk.Frame(split), ttk.Frame(split)
        split.add(left, weight=3)
        split.add(right, weight=2)
        self.api_table = ttk.Treeview(left, columns=('name', 'mode', 'anomaly', 'timestamp'), show='headings', selectmode='browse')
        for key, title, width in [('name', 'Urządzenie', 280), ('mode', 'Tryb pracy', 110), ('anomaly', 'Anomalia', 90), ('timestamp', 'Czas pomiaru', 200)]:
            self.api_table.heading(key, text=title)
            self.api_table.column(key, width=width)
        bar = ttk.Scrollbar(left, orient='vertical', command=self.api_table.yview)
        self.api_table.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        self.api_table.pack(fill='both', expand=True)
        self.api_table.bind('<<TreeviewSelect>>', self.api_detail)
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

    def api_request(self):
        if self.api_busy:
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
        while self.api_next <= now:
            self.api_next += 10
        self.api_timer = self.after(max(1, int((self.api_next - now) * 1000)), self.api_tick)

    def api_tick(self):
        self.api_request()
        self.api_next += 10
        self.schedule_api()

    def poll_api(self):
        try:
            payload, error = self.api_results.get_nowait()
        except Empty:
            pass
        else:
            self.api_busy = False
            if error is not None:
                last = self.api_last_time or 'brak'
                self.api_status.set(f'Dane nieaktualne • ostatni zestaw: {last} • {error}')
            else:
                selected = self.api_table.selection()
                self.api_records = {item['device_id']: item for item in payload['data']}
                self.api_table.delete(*self.api_table.get_children())
                for device_id, item in self.api_records.items():
                    anomaly = item.get('is_anomaly')
                    self.api_table.insert('', 'end', iid=device_id, values=(item.get('device_name', device_id), item.get('operation_mode', '—'), 'Tak' if anomaly is True else 'Nie' if anomaly is False else '—', item.get('timestamp', '—')))
                self.api_last_time = str(payload.get('generated_at') or 'brak')
                self.api_status.set(f'Ostatni zestaw: {self.api_last_time}' if self.api_records else f'Brak urządzeń • {self.api_last_time}')
                choice = selected[0] if selected and selected[0] in self.api_records else next(iter(self.api_records), None)
                if choice:
                    self.api_table.selection_set(choice)
                self.api_detail()
        self.api_poll_timer = self.after(200, self.poll_api)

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

    def _farm_page(self, page):
        toolbar = ttk.Frame(page)
        toolbar.pack(fill='x', pady=(0, 9))
        toolbar.columnconfigure(1, weight=1)
        controls = ttk.Frame(toolbar)
        controls.grid(row=0, column=0, sticky='w')
        ttk.Button(controls, text='▶  Jeden krok', style='Accent.TButton', command=self.step).pack(side='left')
        self.run_button = ttk.Button(controls, text='▶▶  Start automatyczny', command=self.toggle_run)
        self.run_button.pack(side='left', padx=6)
        ttk.Label(controls, text='Odstęp:').pack(side='left', padx=(10, 3))
        self.delay = tk.StringVar(value='1 s')
        ttk.Combobox(controls, textvariable=self.delay, values=['0,5 s', '1 s', '2 s', '5 s'], state='readonly', width=6).pack(side='left')
        ttk.Button(controls, text='Resetuj farmę', command=self.reset).pack(side='left', padx=(14, 0))

        weather = ttk.Frame(toolbar)
        ttk.Label(weather, text='Wiatr (0–30 m/s):').pack(side='left')
        self.wind_target = tk.StringVar(value='8')
        ttk.Spinbox(weather, from_=0, to=30, increment=0.5, textvariable=self.wind_target, width=5).pack(side='left', padx=6)
        ttk.Button(weather, text='Ustaw wiatr', command=self.set_wind).pack(side='left')
        self.wind_status = tk.StringVar(value='Ustawiono: 8 m/s')
        ttk.Label(weather, textvariable=self.wind_status).pack(side='left', padx=(6, 0))
        save_button = ttk.Button(toolbar, text='Zapisz wyniki…', command=self.save)
        save_button.grid(row=0, column=2, sticky='e')

        # Przy węższym oknie przenosimy ustawienia wiatru do drugiego rzędu.
        layout = {'compact': None}
        def arrange_toolbar(event):
            compact = event.width < controls.winfo_reqwidth() + weather.winfo_reqwidth() + save_button.winfo_reqwidth() + 28
            if compact == layout['compact']:
                return
            layout['compact'] = compact
            if compact:
                weather.grid(row=1, column=0, columnspan=3, sticky='w', pady=(6, 0))
            else:
                weather.grid(row=0, column=1, columnspan=1, sticky='w', padx=(12, 8), pady=0)
        toolbar.bind('<Configure>', arrange_toolbar)
        split = ttk.Panedwindow(page, orient='horizontal')
        split.pack(fill='both', expand=True)
        left = ttk.Frame(split, padding=(0, 0, 10, 0))
        right = ttk.Frame(split)
        split.add(left, weight=3)
        split.add(right, weight=2)
        control = ttk.LabelFrame(left, text='Wybrana turbina', padding=8)
        control.pack(fill='x', pady=(0, 8))
        self.detail = ttk.Label(control, text='', style='Metric.TLabel')
        self.detail.pack(anchor='w', pady=(0, 6))
        control_buttons = ttk.Frame(control)
        control_buttons.pack(fill='x')
        self.connection_button = ttk.Button(control_buttons, command=self.toggle_connection)
        self.connection_button.pack(side='left', padx=(0, 6))
        self.anomaly_button = ttk.Button(control_buttons, command=self.toggle_anomaly)
        self.anomaly_button.pack(side='left')
        ttk.Label(left, text='Farma  •  wybierz turbinę, aby zobaczyć szczegóły', style='Metric.TLabel').pack(anchor='w', pady=(0, 5))
        frame = ttk.Frame(left)
        frame.pack(fill='both', expand=True)
        columns = ('id', 'connection', 'wind', 'power', 'rotor', 'operating', 'alarm')
        self.table = ttk.Treeview(frame, columns=columns, show='headings', selectmode='browse')
        for col, label, width in [('id', 'Turbina', 70), ('connection', 'Łączność', 76),
                ('wind', 'Wiatr (m/s)', 100), ('power', 'Moc modelu kW', 115), ('rotor', 'Wirnik (obr/min)', 125),
                ('operating', 'Stan pracy', 125), ('alarm', 'Anomalia', 80)]:
            self.table.heading(col, text=label)
            self.table.column(col, width=width, minwidth=60, stretch=col == 'operating', anchor='w')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.table.tag_configure('offline', background='#fff1df')
        self.table.tag_configure('anomaly', background='#fee9e7')
        self.table.bind('<<TreeviewSelect>>', self.on_select)
        panels = ttk.Panedwindow(right, orient='vertical')
        panels.pack(fill='both', expand=True)
        details_panel = ttk.Frame(panels)
        json_panel = ttk.Frame(panels)
        panels.add(details_panel, weight=3)
        panels.add(json_panel, weight=2)
        ttk.Label(details_panel, text='Szczegóły telemetrii • dane symulowane • ✎ ręcznie', style='Metric.TLabel').pack(anchor='w', pady=(0, 5))
        details_frame = ttk.Frame(details_panel)
        details_frame.pack(fill='both', expand=True)
        self.details_table = ttk.Treeview(details_frame, columns=('name', 'value'), show='headings', selectmode='none', height=3)
        self.details_table.heading('name', text='Parametr')
        self.details_table.heading('value', text='Wartość')
        self.details_table.column('name', width=220, minwidth=160)
        self.details_table.column('value', width=160, minwidth=100)
        details_scroll = ttk.Scrollbar(details_frame, orient='vertical', command=self.details_table.yview)
        self.details_table.configure(yscrollcommand=details_scroll.set)
        self.details_table.pack(side='left', fill='both', expand=True)
        details_scroll.pack(side='right', fill='y')
        ttk.Label(json_panel, text='Wiadomości MQTT • podgląd JSON', style='Metric.TLabel').pack(anchor='w', pady=(6, 2))
        self.json_status = tk.StringVar()
        ttk.Label(json_panel, textvariable=self.json_status, wraplength=420).pack(anchor='w', pady=(0, 4))
        json_frame = ttk.Frame(json_panel)
        json_frame.pack(fill='both', expand=True)
        self.json_view = tk.Text(json_frame, height=5, width=40, wrap='word', font=('Consolas', 9), state='disabled')
        json_scroll = ttk.Scrollbar(json_frame, orient='vertical', command=self.json_view.yview)
        self.json_view.configure(yscrollcommand=json_scroll.set)
        self.json_view.pack(side='left', fill='both', expand=True)
        json_scroll.pack(side='right', fill='y')
        self.status = tk.StringVar(value='Dane są generowane przez symulator.')
        ttk.Label(page, textvariable=self.status, wraplength=1300).pack(fill='x', pady=(6, 0))

    def _mqtt_page(self, page):
        ttk.Label(page, text='Wysyłka symulowanej telemetrii do MQTT', style='Metric.TLabel').pack(anchor='w')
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

    def _manual_page(self, page):
        ttk.Label(page, text='Ręczna zmiana danych telemetrycznych', style='Metric.TLabel').pack(anchor='w')
        selector = ttk.Frame(page)
        selector.pack(fill='x', pady=(0, 8))
        ttk.Label(selector, text='Turbina:').pack(side='left')
        self.manual_turbine = tk.StringVar(value=self.selected)
        choice = ttk.Combobox(selector, textvariable=self.manual_turbine, values=[t['id'] for t in self.farm.turbines], state='readonly', width=7)
        choice.pack(side='left', padx=6)
        choice.bind('<<ComboboxSelected>>', self.select_manual_turbine)
        ttk.Button(selector, text='Zastosuj wartości', style='Accent.TButton', command=self.apply_manual_values).pack(side='left', padx=(10, 6))
        ttk.Button(selector, text='Usuń wszystkie nadpisania tej turbiny', command=self.clear_manual_values).pack(side='left')
        self.manual_status = tk.StringVar(value='Brak ręcznych nadpisań.')
        ttk.Label(page, textvariable=self.manual_status, wraplength=1250).pack(anchor='w', pady=(0, 6))
        outer = ttk.Frame(page)
        outer.pack(fill='both', expand=True)
        canvas = tk.Canvas(outer, highlightthickness=0)
        bar = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        bar.pack(side='right', fill='y')
        rows = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=rows, anchor='nw')
        rows.bind('<Configure>', lambda event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        # Kółko myszy przewija formularz także wtedy, gdy kursor jest nad polem.
        def scroll(event):
            if self.notebook.select() == str(page):
                canvas.yview_scroll(int(-event.delta / 120), 'units')
        self.bind_all('<MouseWheel>', scroll, add='+')
        for col, title in enumerate(('Parametr', 'Ostatni odczyt', 'Wartość ręczna', 'Dopuszczalny zakres')):
            ttk.Label(rows, text=title, style='Metric.TLabel').grid(row=0, column=col, sticky='w', padx=(0, 12), pady=(0, 6))
        self.manual_entries = {}
        self.manual_current = {}
        for row, (key, (label, unit, minimum, maximum)) in enumerate(self.farm.MANUAL_FIELDS.items(), start=1):
            title = f'{label} ({unit})' if unit else label
            ttk.Label(rows, text=title).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=3)
            current = tk.StringVar(value='—')
            ttk.Label(rows, textvariable=current, width=19).grid(row=row, column=1, sticky='w', padx=(0, 12))
            var = tk.StringVar()
            ttk.Entry(rows, textvariable=var, width=19).grid(row=row, column=2, sticky='w', padx=(0, 12))
            ttk.Label(rows, text=f'{minimum:g} – {maximum:g}').grid(row=row, column=3, sticky='w')
            self.manual_entries[key] = var
            self.manual_current[key] = current
        rows.columnconfigure(0, weight=1)
        self.load_manual_values()

    def select_manual_turbine(self, event=None):
        self.selected = self.manual_turbine.get()
        self.table.selection_set(self.selected)
        self.table.see(self.selected)
        self.refresh_detail()
        self.load_manual_values()

    def load_manual_values(self):
        overrides = self.farm.get_manual_values(self.selected)
        for key, var in self.manual_entries.items():
            var.set(str(overrides[key]) if key in overrides else '')
        self.manual_status.set(f'Aktywne nadpisania: {len(overrides)}. Zmiany formularza zastosuj przyciskiem powyżej.')
        self.refresh_manual_current()

    def refresh_manual_current(self):
        if not hasattr(self, 'manual_current'):
            return
        record = self.latest.get(self.selected, {})
        overrides = set(record.get('manual_fields', []))
        for key, var in self.manual_current.items():
            value = self.value(record, key)
            var.set(value + ('  ✎ ręcznie' if key in overrides else ''))

    def apply_manual_values(self):
        values = {}
        try:
            for key, var in self.manual_entries.items():
                text = var.get().strip().replace(',', '.')
                if text:
                    try:
                        values[key] = float(text)
                    except ValueError:
                        label = self.farm.MANUAL_FIELDS[key][0]
                        raise ValueError(f'{label}: podaj liczbę lub pozostaw pole puste.') from None
            # Silnik waliduje wszystkie nowe wartości przed usunięciem pustych pól.
            self.farm.set_manual_values(self.selected, values)
            self.farm.clear_manual_values(self.selected, [key for key in self.manual_entries if key not in values])
        except ValueError as exc:
            messagebox.showerror('Nieprawidłowe dane', str(exc), parent=self)
            return
        self.record_event({'tick': self.farm.tick, 'turbine': self.selected, 'event': 'manual_values', 'value': values.copy()})
        self.load_manual_values()
        self.manual_status.set(f'Zapisano {len(values)} nadpisań turbiny {self.selected}. Będą widoczne od kolejnego kroku.')
        self.status.set(f'Zmieniono wartości ręczne turbiny {self.selected}. Wykonaj kolejny krok, aby zobaczyć efekt.')

    def clear_manual_values(self):
        self.farm.clear_manual_values(self.selected)
        self.record_event({'tick': self.farm.tick, 'turbine': self.selected, 'event': 'manual_values_cleared'})
        self.load_manual_values()
        self.manual_status.set(f'Usunięto nadpisania turbiny {self.selected}. Automatyczne wartości pojawią się w kolejnym kroku.')
        self.status.set(f'Przywrócono automatykę turbiny {self.selected}; efekt od kolejnego kroku.')

    def current(self):
        return next(t for t in self.farm.turbines if t['id'] == self.selected)

    def on_select(self, event=None):
        selection = self.table.selection()
        if selection:
            if self.selected != selection[0]:
                self.selected = selection[0]
                self.manual_turbine.set(self.selected)
                self.load_manual_values()
            self.refresh_detail()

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

    @staticmethod
    def value(record, key, unit=''):
        value = record.get(key) if record else None
        if value is None:
            return '—'
        if isinstance(value, list):
            value = ', '.join(value) if value else 'Brak'
        if isinstance(value, float):
            value = f'{value:.3f}'.rstrip('0').rstrip('.')
        return str(value) + (f' {unit}' if unit else '')

    def refresh(self):
        for t in self.farm.turbines:
            tid = t['id']
            record = self.latest.get(tid, {})
            values = (f'Turbina {tid}', 'Tak' if t['connected'] else 'Brak',
                      self.value(record, 'wind_speed_ms'), self.value(record, 'active_power_kw'),
                      self.value(record, 'rotor_rpm'), self.value(record, 'operating_state'),
                      'Wymuszona' if t['anomaly'] else 'Nie')
            tags = ('offline',) if not t['connected'] else ('anomaly',) if t['anomaly'] else ()
            if self.table.exists(tid):
                self.table.item(tid, values=values, tags=tags)
            else:
                self.table.insert('', 'end', iid=tid, values=values, tags=tags)
        connected = sum(t['connected'] for t in self.farm.turbines)
        anomalies = sum(t['anomaly'] for t in self.farm.turbines)
        records = list(self.latest.values())
        power = sum(r.get('active_power_kw') or 0 for r in records)
        energy = sum(r.get('energy_kwh') or 0 for r in records)
        winds = [r['wind_speed_ms'] for r in records if r.get('wind_speed_ms') is not None]
        wind = sum(winds) / len(winds) if winds else 0
        self.stats.configure(text=f'Krok: {self.farm.tick}  •  Wiatr śr.: {wind:.1f} m/s  •  Moc modelu: {power:,.0f} kW  •  Energia: {energy:,.1f} kWh  •  Łączność: {connected}/{len(self.farm.turbines)}  •  Anomalie: {anomalies}')
        self.table.selection_set(self.selected)
        self.refresh_detail()
        self.refresh_manual_current()

    def refresh_detail(self):
        t = self.current()
        conn = 'połączona' if t['connected'] else 'brak łączności — stan modelu'
        self.detail.configure(text=f"Turbina {t['id']}  •  {conn}  •  {'anomalia włączona' if t['anomaly'] else 'bez wymuszonej anomalii'}")
        self.connection_button.configure(text='Przywróć łączność' if not t['connected'] else 'Utrata łączności')
        self.anomaly_button.configure(text='Wyłącz anomalię' if t['anomaly'] else 'Wywołaj anomalię')
        record = self.latest.get(t['id'], {})
        self.details_table.delete(*self.details_table.get_children())
        for key, label, unit in self.FIELDS:
            if key in record:
                marker = ' ✎' if key in record.get('manual_fields', []) else ''
                self.details_table.insert('', 'end', values=(label + marker, self.value(record, key, unit)))
        if record:
            count = len(record.get('messages', []))
            self.details_table.insert('', 'end', values=('Komunikaty MQTT (symulowane)', f'{count} w ostatnim kroku'))
        messages = record.get('messages', []) if t['connected'] else []
        if not t['connected']:
            description = 'Brak łączności turbiny: nie powstaje wiadomość do wysłania.'
        elif not messages:
            description = 'Brak wiadomości w ostatnim kroku. Wykonaj kolejny krok.'
        else:
            description = f"Temat: {messages[0]['topic']} • krok {record['tick']} • dane symulowane. Stan połączenia w zakładce MQTT."
        self.json_status.set(description)
        scroll_position = self.json_view.yview()[0]
        self.json_view.configure(state='normal')
        self.json_view.delete('1.0', 'end')
        self.json_view.insert('1.0', json.dumps(messages[0]['payload'] if messages else {}, ensure_ascii=False, indent=2))
        self.json_view.configure(state='disabled')
        self.json_view.yview_moveto(scroll_position)

    def record_event(self, event):
        self.events.append(event)
        if len(self.events) > 1000:
            self.events.pop(0)
            self.events_dropped += 1

    def set_wind(self):
        try:
            value = float(self.wind_target.get().replace(',', '.'))
            self.farm.set_wind_target(value)
        except (ValueError, TypeError):
            messagebox.showerror('Nieprawidłowy wiatr', 'Podaj liczbę od 0 do 30 m/s.', parent=self)
            return
        self.wind_status.set(f'Ustawiono: {value:g} m/s')
        self.status.set(f'Ustawiono docelowy wiatr na {value:g} m/s. Prędkość wiatru zmienia się stopniowo.')

    def toggle_connection(self):
        t = self.current()
        self.farm.set_connection(t['id'], not t['connected'])
        self.record_event({'tick': self.farm.tick, 'turbine': t['id'], 'event': 'connection', 'value': t['connected']})
        self.status.set(f"Zmieniono łączność turbiny {t['id']}. Kolejny krok pokaże skutek.")
        self.refresh()

    def toggle_anomaly(self):
        t = self.current()
        self.farm.set_anomaly(t['id'], not t['anomaly'])
        self.record_event({'tick': self.farm.tick, 'turbine': t['id'], 'event': 'anomaly', 'value': t['anomaly']})
        self.status.set(f"Zmieniono anomalię turbiny {t['id']}. Kolejny krok pokaże skutek.")
        self.refresh()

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
        self.refresh()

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
        self.farm.reset()
        self.wind_target.set('8')
        self.wind_status.set('Ustawiono: 8 m/s')
        self.latest.clear()
        self.events.clear()
        self.events_dropped = 0
        self.step()
        self.load_manual_values()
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
        self.stop()
        if self.mqtt_timer is not None:
            self.after_cancel(self.mqtt_timer)
        self.mqtt.disconnect()
        for timer in (self.api_timer, self.api_poll_timer):
            if timer is not None:
                self.after_cancel(timer)
        self.destroy()


def main():
    EcoWindApp().mainloop()


if __name__ == '__main__':
    main()
