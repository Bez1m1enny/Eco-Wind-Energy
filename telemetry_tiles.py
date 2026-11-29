"""Kafelki parametrów pogrupowane według urządzenia."""
import json
import tkinter as tk
from tkinter import ttk

from api_charts import BUTTON_LABELS, METRIC_LABELS, measurement_time
import ui_theme as theme


def display_value(key, value):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return 'Tak' if value else 'Nie'
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    text = str(value)
    label = METRIC_LABELS.get(key, '')
    if isinstance(value, (int, float)) and label.endswith(')') and ' (' in label:
        text += ' ' + label.rsplit(' (', 1)[1][:-1]
    return text


def device_title(device_id, record):
    known = {'wt_01_node': 'Turbina WT-01', 'wt_04_node': 'Turbina WT-04',
             'substation_gw': 'Stacja transformatorowa'}
    return known.get(device_id, str(record.get('device_name') or device_id))


class MetricTile(tk.Frame):
    def __init__(self, master, key, on_select, on_scroll=None):
        super().__init__(master, background='#f3f8f7', highlightthickness=1,
                         highlightbackground='#dce9e7', highlightcolor=theme.ACCENT,
                         takefocus=True, cursor='hand2', padx=7, pady=1)
        self.key = key
        self._on_select = on_select
        tile_label = ('Drgania pominięte' if key == 'raw_vibration_suppressed_for_bandwidth'
                      else BUTTON_LABELS.get(key, METRIC_LABELS.get(key, key)))
        self.name = tk.Label(self, text=tile_label,
                             background='#f3f8f7', foreground='#627c80',
                             font=('Segoe UI', 8), anchor='w', padx=0, pady=0)
        self.name.pack(fill='x')
        self.value = tk.Label(self, background='#f3f8f7', foreground=theme.INK,
                              font=('Segoe UI', 10, 'bold'), anchor='w', justify='left', padx=0, pady=0)
        self.value.pack(fill='x')
        for widget in (self, self.name, self.value):
            widget.bind('<Button-1>', self._clicked)
            if on_scroll:
                widget.bind('<MouseWheel>', on_scroll)
                widget.bind('<Button-4>', on_scroll)
                widget.bind('<Button-5>', on_scroll)
        self.bind('<Return>', self._clicked)
        self.bind('<space>', self._clicked)
        self.value.bind('<Configure>', lambda event: self.value.configure(wraplength=max(60, event.width - 4)))

    def _clicked(self, event=None):
        self.focus_set()
        self._on_select(self.key)

    def update_value(self, value, selected):
        text = display_value(self.key, value)
        if self.value.cget('text') != text:
            self.value.configure(text=text)
        bg = '#dff3ee' if selected else '#f3f8f7'
        self.configure(background=bg, highlightbackground=theme.ACCENT if selected else '#dce9e7')
        self.name.configure(background=bg, foreground=theme.ACCENT_DARK if selected else '#627c80')
        self.value.configure(background=bg)


class DeviceCard(ttk.Frame):
    def __init__(self, master, device_id, on_select, on_select_device, on_scroll=None):
        super().__init__(master, style='Surface.TFrame', padding=(9, 6, 9, 7))
        self.device_id = device_id
        self.on_select = on_select
        self.on_scroll = on_scroll
        self.tiles = {}
        header = ttk.Frame(self, style='Surface.TFrame')
        header.pack(fill='x')
        self.title = ttk.Label(header, style='SurfaceTitle.TLabel', cursor='hand2')
        self.title.pack(side='left', anchor='w')
        self.title.bind('<Button-1>', lambda event: on_select_device(device_id))
        self.freshness = tk.StringVar(master=self)
        self.status = ttk.Label(header, textvariable=self.freshness, style='SurfaceMuted.TLabel')
        self.status.pack(side='right')
        self.detail = tk.StringVar(master=self)
        self.detail_label = ttk.Label(self, textvariable=self.detail, style='SurfaceMuted.TLabel')
        self.detail_label.pack(anchor='w', pady=(1, 4))
        self.grid_frame = ttk.Frame(self, style='Surface.TFrame')
        self.grid_frame.pack(fill='both', expand=True)
        self.grid_frame.columnconfigure((0, 1), weight=1, uniform='metrics')
        self.empty = ttk.Label(self.grid_frame, text='Brak parametrów', style='SurfaceMuted.TLabel')
        if on_scroll:
            for widget in (self, header, self.title, self.status, self.detail_label, self.grid_frame, self.empty):
                widget.bind('<MouseWheel>', on_scroll)
                widget.bind('<Button-4>', on_scroll)
                widget.bind('<Button-5>', on_scroll)

    def update_record(self, record, current, selected_metric=None):
        self.title.configure(text=device_title(self.device_id, record))
        self.freshness.set('AKTUALNY' if current else 'ARCHIWALNY')
        self.status.configure(foreground=theme.ACCENT if current else '#a56810')
        anomaly = record.get('is_anomaly')
        anomaly_text = 'ANOMALIA' if anomaly is True else 'bez anomalii' if anomaly is False else 'stan nieznany'
        if not current and anomaly is not None:
            anomaly_text = 'ostatnio: ' + anomaly_text
        self.detail_label.configure(foreground='#b12f2f' if anomaly is True else theme.MUTED)
        mode = str(record.get('operation_mode') or '—')
        stamp = measurement_time(record.get('timestamp'))
        timestamp = stamp.strftime('%d.%m %H:%M:%S UTC') if stamp else 'czas nieznany'
        self.detail.set(f'{mode}  ·  {anomaly_text}  ·  {timestamp}')
        metrics = record.get('metrics') if isinstance(record.get('metrics'), dict) else {}
        for key in self.tiles.keys() - metrics.keys():
            self.tiles.pop(key).destroy()
        for index, (key, value) in enumerate(metrics.items()):
            if key not in self.tiles:
                self.tiles[key] = MetricTile(self.grid_frame, key,
                                             lambda metric, device=self.device_id: self.on_select(device, metric),
                                             self.on_scroll)
            tile = self.tiles[key]
            tile.grid(row=index // 2, column=index % 2, sticky='nsew', padx=2, pady=2)
            tile.update_value(value, key == selected_metric)
        if metrics:
            self.empty.grid_remove()
        else:
            self.empty.grid(row=0, column=0, sticky='w')
