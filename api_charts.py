"""Wykresy pomiarów API i ograniczona, ulotna historia odczytów."""

from collections import deque
from datetime import datetime, timedelta, timezone
import math
import tkinter as tk
from tkinter import ttk


METRIC_LABELS = {
    'wind_speed_m_s': 'Prędkość wiatru (m/s)',
    'rotor_rpm': 'Obroty wirnika (obr./min)',
    'active_power_mw': 'Moc czynna (MW)',
    'blade_pitch_deg': 'Kąt łopat (°)',
    'gearbox_oil_temp_c': 'Temperatura oleju przekładni (°C)',
    'tinyml_quantized_int8_anomaly_score': 'Wynik anomalii TinyML',
    'raw_vibration_suppressed_for_bandwidth': 'Surowe drgania pominięte',
    'grid_breaker_status': 'Stan wyłącznika sieciowego',
    'cabinet_door_open': 'Otwarte drzwi szafy',
    'total_farm_power_mw': 'Moc farmy (MW)',
    'connected_turbines_online': 'Turbiny online',
    'radio_link_utilization_kbps': 'Wykorzystanie łącza (kb/s)',
    'peer_connection_attempts_min': 'Próby połączenia (1/min)',
}

BUTTON_LABELS = {
    'wind_speed_m_s': 'Wiatr',
    'rotor_rpm': 'Obroty',
    'active_power_mw': 'Moc czynna',
    'blade_pitch_deg': 'Kąt łopat',
    'gearbox_oil_temp_c': 'Temp. oleju',
    'tinyml_quantized_int8_anomaly_score': 'TinyML',
    'raw_vibration_suppressed_for_bandwidth': 'Drgania',
    'grid_breaker_status': 'Wyłącznik',
    'cabinet_door_open': 'Drzwi szafy',
    'total_farm_power_mw': 'Moc farmy',
    'connected_turbines_online': 'Turbiny online',
    'radio_link_utilization_kbps': 'Łącze',
    'peer_connection_attempts_min': 'Połączenia',
}


def numeric_metrics(record):
    """Zwróć tylko skończone liczby, bez wartości logicznych."""
    metrics = record.get('metrics')
    if not isinstance(metrics, dict):
        return {}
    result = {}
    for key, value in metrics.items():
        if not isinstance(key, str) or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        try:
            if math.isfinite(value):
                result[key] = value
        except OverflowError:
            continue
    return result


def plottable_metrics(record):
    """Wartości liczbowe, logiczne i tekstowe dające się przedstawić w czasie."""
    result = numeric_metrics(record)
    metrics = record.get('metrics')
    if isinstance(metrics, dict):
        for key, value in metrics.items():
            if isinstance(key, str) and (isinstance(value, bool) or isinstance(value, str)):
                result[key] = value
    return result


def measurement_time(value):
    """Odczytaj czas pomiaru ze strefą czasową i przelicz go na UTC."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def utc_now():
    return datetime.now(timezone.utc)


class ApiHistory:
    """Ostatnie 600 próbek każdego urządzenia, bez zapisu na dysk."""

    def __init__(self, limit=600, metric_extractor=numeric_metrics):
        self.limit = limit
        self.metric_extractor = metric_extractor
        self.samples = {}
        self.devices = {}
        self.current_metrics = {}

    def update_records(self, records):
        """Przyjmij wyłącznie rekordy zwrócone w bieżącej odpowiedzi API."""
        devices, current_metrics = {}, {}
        for record in records:
            if not isinstance(record, dict):
                continue
            device_id = record.get('device_id')
            if not isinstance(device_id, str) or not device_id:
                continue
            name = record.get('device_name')
            devices[device_id] = name if isinstance(name, str) and name else device_id
            metrics = self.metric_extractor(record)
            current_metrics[device_id] = set(metrics)
            timestamp = measurement_time(record.get('timestamp'))
            if timestamp is not None and metrics:
                history = self.samples.setdefault(device_id, deque(maxlen=self.limit))
                history.append((timestamp, metrics))
        self.devices = devices
        self.current_metrics = current_metrics

    def parameters(self, device_id):
        keys = set(self.current_metrics.get(device_id, ()))
        for _, metrics in self.samples.get(device_id, ()):
            keys.update(metrics)
        return sorted(keys)

    def points(self, device_id, parameter):
        return sorted(((stamp, metrics[parameter])
                       for stamp, metrics in self.samples.get(device_id, ())
                       if parameter in metrics), key=lambda point: point[0])


class ComparisonChart(ttk.LabelFrame):
    """Wspólna oś czasu i skala dla pomiarów WT-01 oraz WT-04."""

    DEVICES = (('wt_01_node', 'WT-01', '#087e78'),
               ('wt_04_node', 'WT-04', '#b04eab'))
    TITLE = 'Porównanie turbin • czas UTC'
    DEFAULT_PARAMETER = 'wind_speed_m_s'
    WINDOW = timedelta(seconds=20)
    EXCLUDED_PARAMETERS = frozenset({'cabinet_door_open', 'grid_breaker_status',
                                     'raw_vibration_suppressed_for_bandwidth'})

    def __init__(self, master, **kwargs):
        super().__init__(master, text=self.TITLE, **kwargs)
        self.history = ApiHistory(metric_extractor=plottable_metrics)
        self.current = set()
        self.reported = set()
        self.records = {}
        self.parameter_keys = []
        self.parameter_buttons = {}
        chart_style = ttk.Style(self)
        chart_style.configure('Chart.Toolbutton', font=('Segoe UI', 9), padding=(2, 0),
                              relief='raised', borderwidth=1)
        chart_style.map('Chart.Toolbutton', relief=[('selected', 'sunken'), ('!selected', 'raised')])
        self.selected_parameter = tk.StringVar(master=self, value='')
        self._button_layout = None
        self.legend = {}
        legend_row = ttk.Frame(self)
        legend_row.pack(fill='x', padx=6)
        for column, (device_id, name, color) in enumerate(self.DEVICES):
            legend_row.columnconfigure(column, weight=1, uniform='legend')
            label = ttk.Label(legend_row, text=f'{name}: oczekiwanie na dane', foreground=color)
            label.grid(row=0, column=column, sticky='w')
            self.legend[device_id] = label
        self.button_frame = ttk.Frame(self)
        self.button_frame.pack(fill='x', padx=6, pady=(2, 0))
        self.button_frame.bind('<Configure>', lambda event: self._layout_buttons(event.width))
        self.parameter_title = ttk.Label(self, text='Wybierz parametr')
        self.parameter_title.pack(anchor='w', padx=6)
        self.canvas = tk.Canvas(self, background='white', highlightthickness=1,
                                highlightbackground='#cbd5d5', height=100)
        self.canvas.pack(fill='both', expand=True, padx=6, pady=(0, 4))
        self.canvas.bind('<Configure>', lambda event: self.draw())
        self._tick_timer = self.after(500, self._tick)
        self.bind('<Destroy>', self._cancel_tick, add='+')

    def _tick(self):
        self._tick_timer = None
        self.draw()
        self._tick_timer = self.after(500, self._tick)

    def _cancel_tick(self, event):
        if event.widget is self and self._tick_timer is not None:
            self.after_cancel(self._tick_timer)
            self._tick_timer = None

    def _layout_buttons(self, width=None):
        if not self.parameter_keys:
            return
        width = width if width is not None else self.button_frame.winfo_width()
        columns = min(len(self.parameter_keys), max(1, min(5, width // 90)))
        layout = (tuple(self.parameter_keys), columns)
        if layout == self._button_layout:
            return
        self._button_layout = layout
        for column in range(5):
            self.button_frame.columnconfigure(column, weight=1 if column < columns else 0,
                                              uniform='buttons' if column < columns else '')
        for index, key in enumerate(self.parameter_keys):
            self.parameter_buttons[key].grid(row=index // columns, column=index % columns,
                                             sticky='ew', padx=2, pady=1)

    def seed_devices(self, records):
        for record in records:
            device_id = record.get('device_id')
            if device_id not in {device[0] for device in self.DEVICES}:
                continue
            self.records[device_id] = record
        self._refresh()

    def update_records(self, records):
        ids = {device[0] for device in self.DEVICES}
        selected = [record for record in records if record.get('device_id') in ids]
        self.reported = {record['device_id'] for record in selected}
        self.current = {record['device_id'] for record in selected
                        if measurement_time(record.get('timestamp')) is not None
                        and plottable_metrics(record)}
        # Po przerwie rozpocznij nową serię, bez łączenia jej z nieaktualnymi danymi.
        for device_id in ids - self.current:
            self.history.samples.pop(device_id, None)
        for record in selected:
            device_id = record['device_id']
            self.records[device_id] = record
        self.history.update_records([record for record in selected if record['device_id'] in self.current])
        self._refresh()

    def mark_unavailable(self):
        self.current.clear()
        self.reported.clear()
        self.history.samples.clear()
        self.history.current_metrics.clear()
        self._refresh()

    def _refresh(self):
        keys = set()
        for device_id, _, _ in self.DEVICES:
            keys.update(self.history.parameters(device_id))
            keys.update(plottable_metrics(self.records.get(device_id, {})))
        keys.difference_update(self.EXCLUDED_PARAMETERS)
        self.parameter_keys = sorted(keys, key=lambda key: (key != self.DEFAULT_PARAMETER, METRIC_LABELS.get(key, key)))
        for key in set(self.parameter_buttons) - keys:
            self.parameter_buttons.pop(key).destroy()
        for key in self.parameter_keys:
            if key not in self.parameter_buttons:
                self.parameter_buttons[key] = ttk.Radiobutton(
                    self.button_frame, text=BUTTON_LABELS.get(key, METRIC_LABELS.get(key, key)),
                    style='Chart.Toolbutton', variable=self.selected_parameter, value=key,
                    command=self.draw)
        if self.selected_parameter.get() not in keys:
            self.selected_parameter.set(self.DEFAULT_PARAMETER if self.DEFAULT_PARAMETER in keys
                                        else self.parameter_keys[0] if self.parameter_keys else '')
        self._layout_buttons()
        for device_id, name, _ in self.DEVICES:
            record = self.records.get(device_id)
            if not record:
                status = 'brak danych'
            else:
                if device_id in self.current:
                    status = 'aktualny'
                    anomaly = record.get('is_anomaly')
                    status += ' • ' + ('ANOMALIA' if anomaly is True else 'brak anomalii' if anomaly is False else 'stan anomalii nieznany')
                else:
                    status = ('brak poprawnego pomiaru' if device_id in self.reported
                              else 'archiwalny / nieaktualny')
                    if record.get('is_anomaly') is True:
                        status += ' • ostatnio ANOMALIA'
            self.legend[device_id].configure(text=f'{name}: {status}')
        self.draw()

    def draw(self):
        now = utc_now()
        cutoff = now - self.WINDOW
        for device_id, samples in list(self.history.samples.items()):
            self.history.samples[device_id] = deque(
                ((stamp, values) for stamp, values in samples if stamp >= cutoff),
                maxlen=self.history.limit)
        parameter = self.selected_parameter.get()
        self.parameter_title.configure(text=METRIC_LABELS.get(parameter, parameter) if parameter else 'Brak parametrów')
        self._draw_parameter(parameter, now)

    def _draw_parameter(self, parameter, now):
        c = self.canvas
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        if width < 180 or height < 60:
            return
        start, end = now - self.WINDOW, now
        series = [(device_id, color, [(stamp, value) for stamp, value in self.history.points(device_id, parameter)
                                     if start <= stamp <= end])
                  for device_id, _, color in self.DEVICES if device_id in self.current]
        points = [point for _, _, values in series for point in values]
        left, right, top, bottom = 70, width - 25, 15, height - 32
        span = self.WINDOW.total_seconds()
        for i in range(3):
            frac = i / 2
            stamp = start + timedelta(seconds=frac * span)
            fmt = '%d.%m %H:%M:%S' if start.date() != end.date() else '%H:%M:%S'
            c.create_text(left + frac * (right - left), bottom + 8, text=stamp.strftime(fmt), anchor='n', fill='#526263')
        c.create_line(left, top, left, bottom, right, bottom, fill='#728a8a')
        if not points:
            c.create_text(width / 2, height / 2, text='Brak aktualnych danych', fill='#526263')
            return
        categorical = any(isinstance(value, (bool, str)) for _, value in points)
        def display(value):
            return 'Tak' if value is True else 'Nie' if value is False else str(value)
        states = sorted({display(value) for _, value in points}) if categorical else []
        scale = 1.0 if categorical else max(abs(float(point[1])) for point in points) or 1.0
        def normalized(value):
            return float(states.index(display(value))) if categorical else float(value) / scale
        values = [normalized(point[1]) for point in points]
        ymin, ymax = min(values), max(values)
        if ymin == ymax:
            pad = max(abs(ymin) * .05, .05)
            ymin, ymax = ymin - pad, ymax + pad
        steps = 2 if height < 125 else 4
        ticks = [(i / steps, f'{(ymin + i / steps * (ymax - ymin)) * scale:.4g}') for i in range(steps + 1)]
        if categorical:
            ticks = [((i - ymin) / (ymax - ymin), state) for i, state in enumerate(states)]
        for frac, label in ticks:
            y = bottom - frac * (bottom - top)
            c.create_line(left, y, right, y, fill='#e3eaea')
            c.create_text(left - 8, y, text=label, anchor='e', fill='#526263', width=left - 12)
        for device_id, color, values in series:
            coords = []
            for stamp, value in values:
                x = left + ((stamp - start).total_seconds() / span if span else .5) * (right - left)
                y = bottom - (normalized(value) - ymin) / (ymax - ymin) * (bottom - top)
                coords.extend((x, y))
            if len(values) > 1:
                c.create_line(*coords, fill=color, width=2, tags=(device_id,))
            elif values:
                x, y = coords
                c.create_oval(x-4, y-4, x+4, y+4, fill=color, outline='', tags=(device_id,))


class SubstationChart(ComparisonChart):
    """Wykres bieżących pomiarów stacji transformatorowej."""

    DEVICES = (('substation_gw', 'Stacja transformatorowa', '#2865a5'),)
    TITLE = 'Stacja transformatorowa • czas UTC'
    DEFAULT_PARAMETER = 'total_farm_power_mw'
    EXCLUDED_PARAMETERS = frozenset()


class ApiCharts(ttk.Frame):
    """Wykresy dopasowane do okna, przewijane przy większej liczbie urządzeń."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self.history = ApiHistory()
        self.panels = {}
        self._archive_seeded = set()
        self.status = tk.StringVar(value='Oczekiwanie na dane z API.')
        ttk.Label(self, textvariable=self.status).pack(anchor='w', pady=(0, 6))
        container = ttk.Frame(self)
        container.pack(fill='both', expand=True)
        self.scroll_canvas = tk.Canvas(container, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(container, orient='vertical', command=self.scroll_canvas.yview)
        self.scroll_canvas.configure(yscrollcommand=self._show_scrollbar)
        self.scroll_canvas.pack(side='left', fill='both', expand=True)
        self.list_frame = ttk.Frame(self.scroll_canvas)
        self.list_window = self.scroll_canvas.create_window((0, 0), window=self.list_frame, anchor='nw')
        self.list_frame.bind('<Configure>', self._update_scrollregion)
        self.scroll_canvas.bind('<Configure>', self._resize_list)
        self.empty_label = ttk.Label(self.list_frame, text='Brak danych do wykreślenia')
        self.empty_label.pack(anchor='center', pady=30)
        for widget in (self.scroll_canvas, self.list_frame, self.empty_label):
            self._bind_scroll(widget)
        ttk.Label(self, text='Czas pomiaru: UTC • Historia w pamięci: do 600 próbek na urządzenie').pack(anchor='w', pady=(6, 0))

    def _bind_scroll(self, widget):
        """Przewijaj tylko po wskazaniu widoku lub wykresu, nie całego okna."""
        widget.bind('<MouseWheel>', self._scroll_wheel)
        widget.bind('<Button-4>', self._scroll_wheel)
        widget.bind('<Button-5>', self._scroll_wheel)

    def _scroll_wheel(self, event):
        if event.num == 4:
            steps = -1
        elif event.num == 5:
            steps = 1
        elif event.delta:
            steps = (-1 if event.delta > 0 else 1) * max(1, abs(event.delta) // 120)
        else:
            return
        self.scroll_canvas.yview_scroll(steps, 'units')
        return 'break'

    def _update_scrollregion(self, event=None):
        self._fit_list()
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox('all'))

    def _resize_list(self, event):
        self.scroll_canvas.itemconfigure(self.list_window, width=event.width)
        self._fit_list()

    def _fit_list(self):
        # Przy niewielkiej liczbie kart rozdziel wolną przestrzeń między nimi;
        # przy większej pozostaw minimalny rozmiar i umożliw przewijanie.
        height = max(self.scroll_canvas.winfo_height(), self.list_frame.winfo_reqheight())
        self.scroll_canvas.itemconfigure(self.list_window, height=height)

    def _show_scrollbar(self, first, last):
        self.scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side='right', fill='y', before=self.scroll_canvas)

    def seed_devices(self, records):
        """Pokaż znane urządzenia i jeden oznaczony pomiar archiwalny WT-04."""
        for record in records:
            if not isinstance(record, dict):
                continue
            device_id = record.get('device_id')
            if (not isinstance(device_id, str) or not device_id or
                    device_id == 'substation_gw' or device_id in self.panels):
                continue
            name = record.get('device_name')
            name = name if isinstance(name, str) and name else device_id
            panel = _DeviceChart(self.list_frame, self.history, device_id, self._bind_scroll)
            panel.bind('<Configure>', self._update_scrollregion, add='+')
            panel.configure(text=f'{name} ({device_id})')
            panel.pack(fill='both', expand=True, pady=(0, 4))
            panel.mark_unavailable('oczekiwanie na dane z API')
            self.panels[device_id] = panel
            # WT-04 ma jeden prawdziwy zapis archiwalny; nie udaje on serii
            # ani bieżącego stanu, a innych urządzeń nie zasilamy archiwum.
            if device_id == 'wt_04_node' and device_id not in self._archive_seeded:
                stamp = measurement_time(record.get('timestamp'))
                metrics = numeric_metrics(record)
                if stamp is not None and metrics and not self.history.samples.get(device_id):
                    self.history.samples[device_id] = deque([(stamp, metrics)], maxlen=self.history.limit)
                    self._archive_seeded.add(device_id)
                    panel.set_archived_point(stamp)
                    panel._update_parameters()
                    panel.draw()
        if self.panels:
            self.empty_label.pack_forget()

    def update_records(self, records):
        records = [record for record in records
                   if not isinstance(record, dict) or record.get('device_id') != 'substation_gw']
        for record in records:
            if not isinstance(record, dict):
                continue
            device_id = record.get('device_id')
            if not isinstance(device_id, str):
                continue
            panel = self.panels.get(device_id)
            if (panel is not None and panel.archived_point and
                    measurement_time(record.get('timestamp')) is not None and numeric_metrics(record)):
                # Nie łącz starego punktu z nową serią linią sugerującą ciągłość.
                self.history.samples.pop(device_id, None)
                panel.set_archived_point(None)
        self.history.update_records(records)
        current = {record['device_id']: record for record in records
                   if isinstance(record, dict) and isinstance(record.get('device_id'), str)
                   and record['device_id']}
        for device_id in sorted(current, key=lambda key: (self.history.devices[key], key)):
            if device_id not in self.panels:
                self.panels[device_id] = _DeviceChart(self.list_frame, self.history, device_id, self._bind_scroll)
                self.panels[device_id].bind('<Configure>', self._update_scrollregion, add='+')
                self.panels[device_id].pack(fill='both', expand=True, pady=(0, 4))
            self.panels[device_id].update_record(current[device_id], self.history.devices[device_id])
        for device_id in self.panels.keys() - current.keys():
            self.panels[device_id].mark_unavailable('urządzenie nie występuje w ostatniej odpowiedzi')
        if self.panels:
            self.empty_label.pack_forget()
        if current:
            self.status.set('Ostatnia odpowiedź API. Urządzenia nieobecne w odpowiedzi oznaczono jako nieaktualne.')
        else:
            self.status.set('Serwer nie zwrócił urządzeń; wcześniejsze dane są nieaktualne.')

    def mark_unavailable(self):
        """Pozostaw wykresy i zaznacz, że nie można potwierdzić ich stanu."""
        self.status.set('Dane nieaktualne — nie udało się pobrać nowej odpowiedzi API.')
        for panel in self.panels.values():
            panel.mark_unavailable('błąd połączenia')


class _DeviceChart(ttk.LabelFrame):
    """Osobny wybór parametru i ostatni znany stan jednego urządzenia."""

    NORMAL_COLOR = '#16837b'
    ANOMALY_COLOR = '#c62828'
    UNKNOWN_COLOR = '#728a8a'

    def __init__(self, master, history, device_id, bind_scroll):
        super().__init__(master, padding=4)
        self.history = history
        self.device_id = device_id
        self.last_known_anomaly = None
        self.parameter_keys = []
        self.color = self.UNKNOWN_COLOR
        self.archived_point = False
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 3))
        parameter_label = ttk.Label(toolbar, text='Parametr:')
        parameter_label.pack(side='left')
        self.parameter_box = ttk.Combobox(toolbar, state='readonly', width=40)
        self.parameter_box.pack(side='left', padx=6)
        self.parameter_box.bind('<<ComboboxSelected>>', lambda event: self.draw())
        self.status = tk.StringVar()
        self.status_label = ttk.Label(toolbar, textvariable=self.status)
        self.status_label.pack(side='left', padx=12)
        self.canvas = tk.Canvas(self, height=110, background='white', highlightthickness=1,
                                highlightbackground='#cbd5d5')
        self.canvas.pack(fill='both', expand=True)
        self.archive_notice = ttk.Label(self, foreground='#a65b00')
        self.canvas.bind('<Configure>', lambda event: self.draw())
        # Combobox zachowuje swoje standardowe zachowanie kółka myszy.
        for widget in (self, toolbar, parameter_label, self.status_label, self.archive_notice, self.canvas):
            bind_scroll(widget)

    def set_archived_point(self, stamp):
        """Oznacz pojedynczy punkt archiwalny, niezależnie od stanu alarmu."""
        self.archived_point = stamp is not None
        if stamp is None:
            self.archive_notice.pack_forget()
        else:
            self.archive_notice.configure(text='ARCHIWALNY POMIAR: ' +
                                          stamp.strftime('%Y-%m-%d %H:%M:%S UTC') +
                                          ' • brak bieżących danych do wykresu')
            self.archive_notice.pack(anchor='w', before=self.canvas, pady=(0, 2))

    def update_record(self, record, name):
        self.configure(text=f'{name} ({self.device_id})')
        anomaly = record.get('is_anomaly')
        if type(anomaly) is bool:
            self.last_known_anomaly = anomaly
            self.color = self.ANOMALY_COLOR if anomaly else self.NORMAL_COLOR
            self.status.set('Anomalia' if anomaly else 'Brak anomalii')
        else:
            self.color = self.ANOMALY_COLOR if self.last_known_anomaly is True else self.UNKNOWN_COLOR
            self.status.set('Stan anomalii nieznany — brak flagi' +
                            ('; ostatnio: anomalia' if self.last_known_anomaly is True else ''))
        self.status_label.configure(foreground=self.color)
        self._update_parameters()
        self.draw()

    def mark_unavailable(self, reason):
        self.color = self.ANOMALY_COLOR if self.last_known_anomaly is True else self.UNKNOWN_COLOR
        self.status.set('Dane nieaktualne — ' + reason +
                        ('; ostatnio: anomalia' if self.last_known_anomaly is True else ''))
        self.status_label.configure(foreground=self.color)
        self.draw()

    def _update_parameters(self):
        previous = self._selected_parameter()
        self.parameter_keys = self.history.parameters(self.device_id)
        self.parameter_box.configure(values=[METRIC_LABELS.get(key, key) for key in self.parameter_keys])
        if self.parameter_keys:
            self.parameter_box.current(self.parameter_keys.index(previous) if previous in self.parameter_keys else 0)
        else:
            self.parameter_box.set('')

    def _selected_parameter(self):
        index = self.parameter_box.current()
        return self.parameter_keys[index] if 0 <= index < len(self.parameter_keys) else None

    def draw(self):
        c = self.canvas
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        if width < 150 or height < 90:
            return
        points = self.history.points(self.device_id, self._selected_parameter())
        if not points:
            c.create_text(width / 2, height / 2, text='Brak danych do wykreślenia', fill='#526263', font=('Segoe UI', 12))
            return
        left, right, top, bottom = 80, width - 30, 16, height - 35
        start, end = points[0][0], points[-1][0]
        span = (end - start).total_seconds()
        xvalues = [(stamp - start).total_seconds() for stamp, _ in points]
        yvalues = [value for _, value in points]
        # Normalizacja przed odejmowaniem zapobiega przepełnieniu dla
        # skończonych wartości o bardzo dużych modułach i różnych znakach.
        scale = max(abs(float(value)) for value in yvalues) or 1.0
        scaled = [float(value) / scale for value in yvalues]
        ymin, ymax = min(scaled), max(scaled)
        if ymin == ymax:
            pad = max(abs(ymin) * 0.05, 0.05)
            ymin = max(-1.0, ymin - pad)
            ymax = min(1.0, ymax + pad)
        for i in range(5):
            frac = i / 4
            y = bottom - frac * (bottom - top)
            c.create_line(left, y, right, y, fill='#e3eaea')
            c.create_text(left - 8, y, text=f'{(ymin + frac * (ymax - ymin)) * scale:.4g}', anchor='e', fill='#526263')
            x = left + frac * (right - left)
            if span or i == 2:
                stamp = start + timedelta(seconds=frac * span)
                time_format = '%d.%m %H:%M:%S' if start.date() != end.date() else '%H:%M:%S'
                c.create_text(x, bottom + 10, text=stamp.strftime(time_format), anchor='n', fill='#526263')
        c.create_line(left, top, left, bottom, right, bottom, fill='#728a8a')
        coords = []
        for xvalue, yvalue in zip(xvalues, scaled):
            x = left + (xvalue / span if span else 0.5) * (right - left)
            y = bottom - (yvalue - ymin) / (ymax - ymin) * (bottom - top)
            coords.extend((x, y))
        if len(points) > 1:
            c.create_line(*coords, fill=self.color, width=2)
        else:
            x, y = coords
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=self.color, outline='')
