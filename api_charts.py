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
    'total_farm_power_mw': 'Moc farmy (MW)',
    'connected_turbines_online': 'Turbiny online',
    'radio_link_utilization_kbps': 'Wykorzystanie łącza (kb/s)',
    'peer_connection_attempts_min': 'Próby połączenia (1/min)',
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


class ApiHistory:
    """Ostatnie 600 próbek każdego urządzenia, bez zapisu na dysk."""

    def __init__(self, limit=600):
        self.limit = limit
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
            metrics = numeric_metrics(record)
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
        return sorted((stamp, metrics[parameter])
                      for stamp, metrics in self.samples.get(device_id, ())
                      if parameter in metrics)


class ApiCharts(ttk.Frame):
    """Zakładka wykresów; update_records należy wywoływać w wątku Tk."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self.history = ApiHistory()
        self.device_ids = []
        self.parameter_keys = []
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 8))
        ttk.Label(toolbar, text='Urządzenie:').pack(side='left')
        self.device_box = ttk.Combobox(toolbar, state='readonly', width=48)
        self.device_box.pack(side='left', padx=(6, 16))
        self.device_box.bind('<<ComboboxSelected>>', self._device_changed)
        ttk.Label(toolbar, text='Parametr:').pack(side='left')
        self.parameter_box = ttk.Combobox(toolbar, state='readonly', width=39)
        self.parameter_box.pack(side='left', padx=6)
        self.parameter_box.bind('<<ComboboxSelected>>', lambda event: self._draw())
        self.status = tk.StringVar(value='Oczekiwanie na dane z API.')
        ttk.Label(self, textvariable=self.status).pack(anchor='w', pady=(0, 6))
        self.canvas = tk.Canvas(self, background='white', highlightthickness=1,
                                highlightbackground='#cbd5d5')
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda event: self._draw())
        ttk.Label(self, text='Czas pomiaru: UTC • Historia w pamięci: do 600 próbek na urządzenie').pack(anchor='w', pady=(6, 0))

    def update_records(self, records):
        previous = self._selected_device()
        self.history.update_records(records)
        self.status.set('Dane z ostatniej poprawnej odpowiedzi API.' if records else 'Serwer nie zwrócił urządzeń.')
        self.device_ids = sorted(self.history.devices,
                                 key=lambda key: (self.history.devices[key], key))
        self.device_box.configure(values=[f'{self.history.devices[key]} ({key})' for key in self.device_ids])
        if self.device_ids:
            self.device_box.current(self.device_ids.index(previous) if previous in self.device_ids else 0)
        else:
            self.device_box.set('')
        self._device_changed()

    def mark_unavailable(self):
        """Pozostaw dotychczasowy wykres i zaznacz brak połączenia."""
        self.status.set('Dane nieaktualne — nie udało się pobrać nowej odpowiedzi API.')

    def _selected_device(self):
        index = self.device_box.current()
        return self.device_ids[index] if 0 <= index < len(self.device_ids) else None

    def _device_changed(self, event=None):
        previous = self._selected_parameter()
        self.parameter_keys = self.history.parameters(self._selected_device())
        self.parameter_box.configure(values=[METRIC_LABELS.get(key, key) for key in self.parameter_keys])
        if self.parameter_keys:
            self.parameter_box.current(self.parameter_keys.index(previous) if previous in self.parameter_keys else 0)
        else:
            self.parameter_box.set('')
        self._draw()

    def _selected_parameter(self):
        index = self.parameter_box.current()
        return self.parameter_keys[index] if 0 <= index < len(self.parameter_keys) else None

    def _draw(self):
        c = self.canvas
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        if width < 150 or height < 120:
            return
        device, parameter = self._selected_device(), self._selected_parameter()
        points = self.history.points(device, parameter)
        if not points:
            c.create_text(width / 2, height / 2, text='Brak danych do wykreślenia', fill='#526263', font=('Segoe UI', 12))
            return
        left, right, top, bottom = 80, width - 30, 30, height - 65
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
            c.create_line(*coords, fill='#16837b', width=2)
        else:
            x, y = coords
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill='#16837b', outline='')
