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
    if key == 'grid_breaker_status':
        value = {'CLOSED_SYNCHRONIZED': 'Załączony', 'OPEN': 'Otwarty'}.get(value, value)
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
    def __init__(self, master, key, on_select):
        super().__init__(master, background='#f3f8f7', highlightthickness=1,
                         highlightbackground='#dce9e7', highlightcolor=theme.ACCENT,
                         takefocus=True, cursor='hand2', padx=5, pady=1)
        self.key = key
        self._on_select = on_select
        compact_labels = {'telemetry_integrity_status': 'Integralność',
                          'generator_winding_temp_c': 'Temp. generatora',
                          'blade_pitch_target_deg': 'Zadany kąt',
                          'raw_vibration_suppressed_for_bandwidth': 'Drgania pominięte'}
        tile_label = compact_labels.get(key, BUTTON_LABELS.get(key, METRIC_LABELS.get(key, key)))
        self.name = tk.Label(self, text=tile_label,
                             background='#f3f8f7', foreground='#627c80',
                             font=('Segoe UI', 8), anchor='w', padx=0, pady=0)
        self.name.pack(fill='x')
        self.value = tk.Label(self, background='#f3f8f7', foreground=theme.INK,
                              font=('Segoe UI', 9, 'bold'), anchor='w', justify='left', padx=0, pady=0)
        self.value.pack(fill='x')
        for widget in (self, self.name, self.value):
            widget.bind('<Button-1>', self._clicked)
        self.bind('<Return>', self._clicked)
        self.bind('<space>', self._clicked)
        self.value.bind('<Configure>', lambda event: self.value.configure(wraplength=max(60, event.width - 4)))
        self.name.bind('<Configure>', lambda event: self.name.configure(wraplength=max(60, event.width - 4)))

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
    def __init__(self, master, device_id, on_select, on_select_device):
        super().__init__(master, style='Surface.TFrame', padding=(9, 6, 9, 7),
                         relief='solid', borderwidth=1)
        self.device_id = device_id
        self.on_select = on_select
        self.tiles = {}
        header = ttk.Frame(self, style='Surface.TFrame')
        header.pack(fill='x')
        header.columnconfigure(0, weight=1)
        self.title = ttk.Label(header, style='SurfaceTitle.TLabel', cursor='hand2')
        self.title.grid(row=0, column=0, sticky='w')
        self.title.bind('<Button-1>', lambda event: on_select_device(device_id))
        self.title.bind('<Configure>', lambda event: self.title.configure(wraplength=max(80, event.width - 4)))
        self.device_status = tk.StringVar(master=self)
        self.status_label = ttk.Label(header, textvariable=self.device_status, style='SurfaceMuted.TLabel',
                                      font=('Segoe UI', 9, 'bold'), anchor='center', padding=(7, 2))
        self.status_label.grid(row=0, column=1, sticky='e', padx=(4, 0))
        self.freshness = tk.StringVar(master=self)
        detail_row = ttk.Frame(self, style='Surface.TFrame')
        detail_row.pack(fill='x', pady=(1, 4))
        self.detail = tk.StringVar(master=self)
        self.detail_label = ttk.Label(detail_row, textvariable=self.detail, style='SurfaceMuted.TLabel',
                                      font=('Segoe UI', 8))
        self.detail_label.pack(side='left')
        self.freshness_label = ttk.Label(detail_row, textvariable=self.freshness, style='SurfaceMuted.TLabel',
                                         font=('Segoe UI', 8))
        self.ml_summary = tk.StringVar(master=self)
        self.ml_label = ttk.Label(self, textvariable=self.ml_summary, style='SurfaceMuted.TLabel',
                                  font=('Segoe UI', 8, 'bold'))
        self.grid_frame = ttk.Frame(self, style='Surface.TFrame')
        self.grid_frame.pack(fill='both', expand=True)
        self.metric_columns = 3
        self.grid_frame.columnconfigure((0, 1, 2), weight=1, uniform='metrics')
        self.grid_frame.bind('<Configure>', self._resize_metrics)
        self.empty = ttk.Label(self.grid_frame, text='Brak parametrów', style='SurfaceMuted.TLabel')

    def _resize_metrics(self, event):
        columns = 2 if event.width < 285 else 3
        if columns == self.metric_columns:
            return
        self.metric_columns = columns
        for column in range(3):
            self.grid_frame.columnconfigure(column, weight=1 if column < columns else 0,
                                            uniform='metrics' if column < columns else '')
        self._layout_metrics()

    def _layout_metrics(self):
        for index, tile in enumerate(self.tiles.values()):
            tile.grid(row=index // self.metric_columns, column=index % self.metric_columns,
                      sticky='nsew', padx=1, pady=1)

    def update_record(self, record, current, selected_metric=None):
        self.title.configure(text=device_title(self.device_id, record))
        self.freshness.set('AKTUALNE DANE' if current else 'DANE ARCHIWALNE')
        if current:
            self.freshness_label.pack_forget()
        elif not self.freshness_label.winfo_manager():
            self.freshness_label.pack(side='left', padx=(8, 0))
        anomaly = record.get('is_anomaly')
        if not current:
            status, color = 'NIEZNANY', '#8a580b'
        elif anomaly is True:
            status, color = 'ANOMALIA', '#a42d2d'
        elif anomaly is False:
            status, color = 'BEZ ANOMALII', '#23663b'
        else:
            status, color = 'BRAK OCENY', '#111111'
        self.device_status.set(status)
        self.status_label.configure(foreground=color, background=theme.SURFACE)
        ml_info = record.get('ml_analysis')
        if isinstance(ml_info, dict) and ml_info.get('predicted_label'):
            label_pl = ml_info['predicted_label']
            score = ml_info.get('anomaly_score', 0.0)
            conf = ml_info.get('confidence', 0.0)
            ml_color = '#a42d2d' if ml_info.get('is_anomaly') else '#23663b'
            if not current:
                ml_color = '#8a580b'
            self.ml_summary.set(f'ML: {label_pl} · wynik {score:.2f} (pewność {conf:.0%})')
            self.ml_label.configure(foreground=ml_color)
            if not self.ml_label.winfo_manager():
                self.ml_label.pack(anchor='w', before=self.grid_frame, pady=(0, 3))
        else:
            self.ml_summary.set('')
            if self.ml_label.winfo_manager():
                self.ml_label.pack_forget()
        stamp = measurement_time(record.get('timestamp'))
        self.detail.set(stamp.strftime('%d.%m.%Y %H:%M:%S UTC') if stamp else 'Data i czas nieznane')
        metrics = record.get('metrics') if isinstance(record.get('metrics'), dict) else {}
        for key in self.tiles.keys() - metrics.keys():
            self.tiles.pop(key).destroy()
        for key, value in metrics.items():
            if key not in self.tiles:
                self.tiles[key] = MetricTile(self.grid_frame, key,
                                             lambda metric, device=self.device_id: self.on_select(device, metric))
            tile = self.tiles[key]
            tile.update_value(value, key == selected_metric)
        self._layout_metrics()
        if metrics:
            self.empty.grid_remove()
        else:
            self.empty.grid(row=0, column=0, sticky='w')
