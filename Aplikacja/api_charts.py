"""Wykresy pomiarów API i ograniczona, ulotna historia odczytów."""

from collections import deque
from datetime import datetime, timedelta, timezone
import math
import time
import tkinter as tk
from tkinter import ttk, font
import ui_theme as theme
from devices import TURBINES, device_sort_key


METRIC_LABELS = {
    'wind_speed_m_s': 'Prędkość wiatru (m/s)',
    'rotor_rpm': 'Obroty wirnika (obr./min)',
    'active_power_mw': 'Moc czynna (MW)',
    'blade_pitch_deg': 'Kąt łopat (°)',
    'gearbox_oil_temp_c': 'Temperatura oleju przekładni (°C)',
    'generator_winding_temp_c': 'Temperatura uzwojenia generatora (°C)',
    'blade_pitch_target_deg': 'Zadany kąt łopat (°)',
    'pitch_control_status': 'Stan ustawiania łopat',
    'telemetry_integrity_status': 'Integralność danych telemetrycznych',
    'station_power_status': 'Stan zasilania stacji',
    'radio_link_status': 'Stan łącza radiowego',
    'tinyml_quantized_int8_anomaly_score': 'Wynik anomalii TinyML',
    'ml_anomaly_score': 'Wynik anomalii ML',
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
    'generator_winding_temp_c': 'Temp. generatora',
    'blade_pitch_target_deg': 'Zadany kąt łopat',
    'pitch_control_status': 'Napęd łopat',
    'telemetry_integrity_status': 'Integralność danych',
    'station_power_status': 'Zasilanie stacji',
    'radio_link_status': 'Stan łącza',
    'tinyml_quantized_int8_anomaly_score': 'TinyML',
    'ml_anomaly_score': 'Wynik ML',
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


def animation_time():
    return time.monotonic()


def fade_color(color, background, opacity):
    """Zmieszaj kolor linii z tłem płótna, ponieważ Tk nie obsługuje alfa."""
    opacity = max(0.0, min(1.0, opacity))
    foreground = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    base = [int(background[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02x%02x%02x' % tuple(round(b + (f - b) * opacity) for f, b in zip(foreground, base))


def easing(progress):
    progress = max(0.0, min(1.0, progress))
    return progress * progress * (3 - 2 * progress)


def smooth_line(points, subdivisions=6):
    """Interpoluj punkty bez przekraczania zakresu sąsiednich pomiarów."""
    unique = []
    for x, y in points:
        if unique and x <= unique[-1][0]:
            # Przy jednakowym czasie przyjmij ostatni odczyt.
            unique[-1] = (x, y)
        else:
            unique.append((x, y))
    if len(unique) < 3:
        return unique
    widths = [unique[i + 1][0] - unique[i][0] for i in range(len(unique) - 1)]
    slopes = [(unique[i + 1][1] - unique[i][1]) / widths[i] for i in range(len(widths))]
    tangents = [slopes[0]]
    for i in range(1, len(unique) - 1):
        previous, following = slopes[i - 1], slopes[i]
        if previous == 0 or following == 0 or (previous < 0) != (following < 0):
            tangents.append(0.0)
        else:
            w1 = 2 * widths[i] + widths[i - 1]
            w2 = widths[i] + 2 * widths[i - 1]
            tangents.append((w1 + w2) / (w1 / previous + w2 / following))
    tangents.append(slopes[-1])
    result = [unique[0]]
    for i, width in enumerate(widths):
        x0, y0 = unique[i]
        x1, y1 = unique[i + 1]
        for step in range(1, subdivisions + 1):
            if step == subdivisions:
                result.append((x1, y1))
                continue
            t = step / subdivisions
            y = ((2*t**3 - 3*t**2 + 1) * y0 + (t**3 - 2*t**2 + t) * width * tangents[i]
                 + (-2*t**3 + 3*t**2) * y1 + (t**3 - t**2) * width * tangents[i + 1])
            result.append((x0 + t * width, y))
    return result


def step_line(points):
    """Stan utrzymuje się do kolejnego pomiaru, bez wartości pośrednich."""
    if not points:
        return []
    result = [points[0]]
    for x, y in points[1:]:
        result.extend(((x, result[-1][1]), (x, y)))
    return result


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
               ('wt_04_node', 'WT-04', '#8b5bb2'))
    TITLE = '  Turbiny  /  ostatnie 20 s  '
    DEFAULT_PARAMETER = 'wind_speed_m_s'
    WINDOW = timedelta(seconds=20)
    FRAME_INTERVAL_MS = 50
    FADE_SECONDS = 0.3
    EXCLUDED_PARAMETERS = frozenset({'cabinet_door_open', 'grid_breaker_status',
                                     'raw_vibration_suppressed_for_bandwidth'})

    def __init__(self, master, show_controls=True, **kwargs):
        super().__init__(master, text=self.TITLE, style='Surface.TLabelframe', **kwargs)
        self.history = ApiHistory(metric_extractor=plottable_metrics)
        self.current = set()
        self.reported = set()
        self.records = {}
        self.parameter_keys = []
        self.parameter_buttons = {}
        chart_style = ttk.Style(self)
        chart_style.configure('Chart.Toolbutton', font=('Segoe UI', 9), padding=(3, 1),
                              background='#edf5f4', foreground='#48666b',
                              bordercolor='#dce9e7', lightcolor='#dce9e7', darkcolor='#dce9e7',
                              relief='flat', borderwidth=1)
        chart_style.map('Chart.Toolbutton', background=[('selected', '#087e78'), ('active', '#daeeea')],
                        foreground=[('selected', '#ffffff')], relief=[('selected', 'flat')])
        self.selected_parameter = tk.StringVar(master=self, value='')
        self._displayed_parameter = None
        self._switch_started = None
        self._visible = {}
        self._fade_in = {}
        self._fade_out = {}
        self._button_layout = None
        self.legend = {}
        legend_row = ttk.Frame(self, style='Surface.TFrame')
        self.legend_row = legend_row
        legend_row.pack(fill='x', padx=6)
        for column, (device_id, name, color) in enumerate(self.DEVICES):
            legend_row.columnconfigure(column, weight=1, uniform='legend')
            label = ttk.Label(legend_row, text=f'{name}: oczekiwanie na dane',
                              style='Surface.TLabel', foreground=color, font=('Segoe UI', 9))
            label.grid(row=0, column=column, sticky='w')
            self.legend[device_id] = label
        self.button_frame = ttk.Frame(self, style='Surface.TFrame')
        if show_controls:
            self.button_frame.pack(fill='x', padx=6, pady=(2, 0))
        self.button_frame.bind('<Configure>', lambda event: self._layout_buttons(event.width))
        self.parameter_title = ttk.Label(self, text='Wybierz parametr', style='SurfaceMuted.TLabel')
        self.parameter_title.pack(anchor='w', padx=6)
        self._axis_font = font.Font(root=self, family='Segoe UI', size=8)
        self.canvas = tk.Canvas(self, background=theme.CHART_BG, highlightthickness=0, height=100)
        self.canvas.pack(fill='both', expand=True, padx=6, pady=(0, 4))
        self.canvas.bind('<Configure>', lambda event: self.draw())
        self._tick_timer = self.after(self.FRAME_INTERVAL_MS, self._tick)
        self.bind('<Destroy>', self._cancel_tick, add='+')

    def _tick(self):
        self._tick_timer = None
        self.draw()
        self._tick_timer = self.after(self.FRAME_INTERVAL_MS, self._tick)

    def _cancel_tick(self, event):
        if event.widget is self:
            self.stop_animation()

    def stop_animation(self):
        if self._tick_timer is not None:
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
            if device_id in self.current:
                missing = self.history.current_metrics.get(device_id, set()) - set(plottable_metrics(record))
                if missing and device_id in self.history.samples:
                    # Po przerwie w konkretnym parametrze nie łącz starej i nowej serii.
                    cleaned = ((stamp, {key: value for key, value in metrics.items() if key not in missing})
                               for stamp, metrics in self.history.samples[device_id])
                    self.history.samples[device_id] = deque(
                        ((stamp, metrics) for stamp, metrics in cleaned if metrics), maxlen=self.history.limit)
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
        forced = getattr(self, '_forced_parameter', None)
        if forced is not None:
            keys.add(forced)
        keys.difference_update(self.EXCLUDED_PARAMETERS)
        self.parameter_keys = sorted(keys, key=lambda key: (key != self.DEFAULT_PARAMETER, METRIC_LABELS.get(key, key)))
        for key in set(self.parameter_buttons) - keys:
            self.parameter_buttons.pop(key).destroy()
        for key in self.parameter_keys:
            if key not in self.parameter_buttons:
                self.parameter_buttons[key] = ttk.Radiobutton(
                    self.button_frame, text=BUTTON_LABELS.get(key, METRIC_LABELS.get(key, key)),
                    style='Chart.Toolbutton', variable=self.selected_parameter, value=key,
                    command=self._select_parameter)
        if (self.selected_parameter.get() not in keys and
                not (getattr(self, '_allow_empty_selection', False) and not self.selected_parameter.get())):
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

    def _select_parameter(self):
        if self.selected_parameter.get() != self._displayed_parameter:
            self._switch_started = animation_time()
        else:
            self._switch_started = None
        self.draw()

    def draw(self):
        now = utc_now()
        frame_time = animation_time()
        cutoff = now - self.WINDOW
        for device_id, samples in list(self.history.samples.items()):
            self.history.samples[device_id] = deque(
                ((stamp, values) for stamp, values in samples if stamp >= cutoff),
                maxlen=self.history.limit)
        requested = self.selected_parameter.get()
        requested_group = getattr(self, '_requested_group', None)
        displayed_group = getattr(self, '_displayed_group', None)
        context_changed = requested != self._displayed_parameter or requested_group != displayed_group
        switch_opacity = 1.0
        if self._displayed_parameter is None:
            self._displayed_parameter = requested
            if hasattr(self, '_requested_group'):
                self._displayed_group = requested_group
                self._show_group()
        elif context_changed:
            if self._switch_started is None:
                self._switch_started = frame_time
            progress = (frame_time - self._switch_started) / self.FADE_SECONDS
            if progress >= 1:
                self._displayed_parameter = requested
                if hasattr(self, '_requested_group'):
                    self._displayed_group = requested_group
                    self._show_group()
                self._switch_started = None
                self._visible.clear()
                self._fade_in.clear()
                self._fade_out.clear()
            else:
                switch_opacity = 1 - easing(progress)
        else:
            self._switch_started = None
        parameter = self._displayed_parameter
        self.parameter_title.configure(text=METRIC_LABELS.get(parameter, parameter) if parameter else '')
        self._draw_parameter(parameter, now, frame_time, switch_opacity)

    def _draw_parameter(self, parameter, now, frame_time, switch_opacity):
        c = self.canvas
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        if width < 180 or height < 60:
            return
        start, end = now - self.WINDOW, now
        group = getattr(self, '_displayed_group', None)
        if group == ():
            c.create_text(width / 2, height / 2, text='Wybierz kafelek, aby wyświetlić wykres',
                          fill='#82979a', font=('Segoe UI', 10))
            return
        series = [(device_id, color, [(stamp, value) for stamp, value in self.history.points(device_id, parameter)
                                     if start <= stamp <= end])
                  for device_id, _, color in self.DEVICES
                  if device_id in self.current and parameter in self.history.current_metrics.get(device_id, ())
                  and (group is None or device_id in group)]
        active = {device_id: (color, values) for device_id, color, values in series if values}
        selected_missing = group is not None and bool(group) and not active
        if hasattr(self, '_update_title'):
            self._update_title(active)
        for device_id in self._visible.keys() - active.keys():
            color, values, opacity = self._visible[device_id]
            if (selected_missing or device_id not in self.current or
                    parameter not in self.history.current_metrics.get(device_id, ())):
                self._fade_out.pop(device_id, None)
            else:
                self._fade_out[device_id] = (frame_time, opacity, color, values)
            self._fade_in.pop(device_id, None)
        render_series = []
        visible = {}
        for device_id, (color, values) in active.items():
            if device_id not in self._visible:
                previous = self._fade_out.pop(device_id, None)
                initial = 0.0 if previous is None else previous[1] * (1 - easing((frame_time - previous[0]) / self.FADE_SECONDS))
                self._fade_in[device_id] = (frame_time, initial)
            started, initial = self._fade_in.get(device_id, (frame_time - self.FADE_SECONDS, 1.0))
            opacity = initial + (1 - initial) * easing((frame_time - started) / self.FADE_SECONDS)
            if opacity >= 1:
                self._fade_in.pop(device_id, None)
            visible[device_id] = (color, values, opacity)
            render_series.append((device_id, color, values, opacity * switch_opacity, False))
        self._visible = visible
        for device_id, (started, initial, color, values) in list(self._fade_out.items()):
            progress = (frame_time - started) / self.FADE_SECONDS
            values = [(stamp, value) for stamp, value in values if start <= stamp <= end]
            if (selected_missing or device_id not in self.current or
                    parameter not in self.history.current_metrics.get(device_id, ()) or
                    progress >= 1 or not values):
                self._fade_out.pop(device_id, None)
                continue
            render_series.append((device_id, color, values, initial * (1 - easing(progress)) * switch_opacity, True))
        points = [point for _, _, values, _, _ in render_series for point in values]
        left, right, top, bottom = 70, width - 25, 15, height - 32
        categorical = any(isinstance(value, (bool, str)) for _, value in points)
        def display(value):
            return 'Tak' if value is True else 'Nie' if value is False else str(value)
        if categorical:
            label_width = max(self._axis_font.measure(display(value)) for _, value in points)
            left = min(max(left, label_width + 18), max(left, int(width * 0.35)))
        span = self.WINDOW.total_seconds()
        for i in range(3):
            frac = i / 2
            stamp = start + timedelta(seconds=frac * span)
            fmt = '%d.%m %H:%M:%S' if start.date() != end.date() else '%H:%M:%S'
            c.create_text(left + frac * (right - left), bottom + 8, text=stamp.strftime(fmt), anchor='n', fill='#789096', font=('Segoe UI', 8))
        c.create_line(left, top, left, bottom, right, bottom, fill='#c7d9d9')
        if not active:
            selected_device = group[0] if group and len(group) == 1 else None
            name = next((label for key, label, _ in self.DEVICES if key == selected_device), None)
            message = f'Brak aktualnych danych: {name}' if selected_missing and name else 'Brak aktualnych danych'
            c.create_text(width / 2, height / 2, text=message, fill='#82979a', font=('Segoe UI', 10))
        if not points:
            return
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
            c.create_line(left, y, right, y, fill='#e4eeee')
            c.create_text(left - 8, y, text=label, anchor='e', fill='#789096', width=left - 12, font=('Segoe UI', 8))
        for device_id, color, values, opacity, fading in render_series:
            color = fade_color(color, theme.CHART_BG, opacity)
            tags = ('fading_series',) if fading else (device_id,)
            coords = []
            for stamp, value in values:
                x = left + ((stamp - start).total_seconds() / span if span else .5) * (right - left)
                y = bottom - (normalized(value) - ymin) / (ymax - ymin) * (bottom - top)
                coords.append((x, y))
            if len(coords) > 1:
                if categorical:
                    coords = step_line(coords)
                else:
                    coords = smooth_line(coords)
                flat_coords = [coordinate for point in coords for coordinate in point]
                if len(coords) > 1:
                    c.create_line(*flat_coords, fill=color, width=2, tags=tags,
                                  dash=(4, 3) if fading else ())
                else:
                    x, y = coords[0]
                    c.create_oval(x-4, y-4, x+4, y+4, fill=color, outline='', tags=tags)
            elif coords:
                x, y = coords[0]
                c.create_oval(x-4, y-4, x+4, y+4, fill=color, outline='', tags=tags)


class SubstationChart(ComparisonChart):
    """Wykres bieżących pomiarów stacji transformatorowej."""

    DEVICES = (('substation_gw', 'Stacja transformatorowa', '#346fa4'),)
    TITLE = '  Stacja transformatorowa  /  ostatnie 20 s  '
    DEFAULT_PARAMETER = 'total_farm_power_mw'
    EXCLUDED_PARAMETERS = frozenset()


class TelemetryChart(ComparisonChart):
    """Jeden wykres: porównanie turbin albo wybrane inne urządzenie."""

    DEVICES = (('wt_01_node', 'WT-01', '#087e78'),
               ('wt_04_node', 'WT-04', '#8b5bb2'),
               ('substation_gw', 'Stacja transformatorowa', '#346fa4'))
    EXCLUDED_PARAMETERS = frozenset()
    TURBINES = tuple(TURBINES)
    TITLE = '  Wykres  '

    def __init__(self, master, **kwargs):
        self._requested_group = ()
        self._displayed_group = ()
        self._forced_parameter = None
        self._allow_empty_selection = True
        super().__init__(master, show_controls=False, **kwargs)
        self._show_group()

    def register_device(self, device_id, name):
        if any(key == device_id for key, _, _ in self.DEVICES):
            return
        colors = ('#087e78', '#346fa4', '#b06d36', '#8b5bb2', '#b24d65',
                  '#568d43', '#8b6a30', '#b044a2', '#24747c', '#b46624',
                  '#4c64b5', '#a54e36', '#527937', '#794aa2', '#217685')
        color = colors[list(self.TURBINES).index(device_id) % len(colors)] if device_id in self.TURBINES else '#b06d36'
        self.DEVICES = (*self.DEVICES, (device_id, name, color))
        self.legend[device_id] = ttk.Label(self.legend_row, text=f'{name}: oczekiwanie na dane',
                                           style='Surface.TLabel', foreground=color,
                                           font=('Segoe UI', 9))

    def select_plots(self, device_ids, parameter):
        group = tuple(device_ids)
        if len(group) == 2 and all(device in self.TURBINES for device in group):
            group = tuple(sorted(group, key=device_sort_key))
        self._forced_parameter = parameter or None
        self._requested_group = group
        self.selected_parameter.set(parameter or '')
        now = utc_now()
        available = any(device_id in self.current and
                        parameter in self.history.current_metrics.get(device_id, ()) and
                        any(now - self.WINDOW <= stamp <= now for stamp, _ in self.history.points(device_id, parameter))
                        for device_id in group)
        if (not available and group) or not self._visible:
            self._displayed_parameter = parameter or ''
            self._displayed_group = self._requested_group
            self._switch_started = None
            self._visible.clear()
            self._fade_in.clear()
            self._fade_out.clear()
            self._show_group()
        elif parameter and parameter == self._displayed_parameter and group != self._displayed_group:
            # Zmiana liczby turbin nie wygasza serii, która pozostaje włączona.
            self._displayed_group = group
            self._switch_started = None
            self._show_group()
        elif ((parameter or '') != self._displayed_parameter or self._requested_group != self._displayed_group):
            self._switch_started = animation_time()
        self.draw()

    def _show_group(self):
        for column in range(len(self.DEVICES)):
            self.legend_row.columnconfigure(column, weight=0, uniform='')
        for label in self.legend.values():
            label.grid_remove()
        for column, device_id in enumerate(self._displayed_group):
            if device_id in self.legend:
                self.legend_row.columnconfigure(column, weight=1, uniform='legend')
                self.legend[device_id].grid(row=0, column=column, sticky='w')
        self._update_title({})

    def _update_title(self, active):
        displayed = tuple(device for device in self._displayed_group if device in active)
        if not displayed and len(self._displayed_group) == 1:
            displayed = self._displayed_group
        if len(displayed) == 2 and all(device in self.TURBINES for device in displayed):
            name = 'Turbiny ' + ' i '.join('WT-' + device.split('_')[1] for device in displayed)
        elif len(displayed) == 1:
            device_id = displayed[0]
            if device_id in self.TURBINES:
                name = TURBINES[device_id]
            else:
                name = next((label for key, label, _ in self.DEVICES if key == device_id), device_id)
        else:
            name = 'Wykres'
        text = f'  {name}  '
        if self.cget('text') != text:
            self.configure(text=text)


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
        self.status = tk.StringVar(master=self)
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
