"""Kafelki parametrów pogrupowane według urządzenia."""
import json
import tkinter as tk
from tkinter import ttk

from api_charts import BUTTON_LABELS, METRIC_LABELS, measurement_time
from devices import DEVICES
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
    return DEVICES.get(device_id, str(record.get('device_name') or device_id))


class MetricTile(tk.Frame):
    def __init__(self, master, key, on_select, *, compact=False, on_scroll=None, on_layout=None):
        super().__init__(master, background='#f3f8f7', highlightthickness=1,
                         highlightbackground='#dce9e7', highlightcolor=theme.ACCENT,
                         takefocus=bool(on_select), cursor='hand2' if on_select else '',
                         padx=3 if compact else 5, pady=0 if compact else 1)
        self.key = key
        self._on_select = on_select
        self.inline = False
        compact_labels = {'telemetry_integrity_status': 'Integralność',
                          'generator_winding_temp_c': 'Temp. generatora',
                          'blade_pitch_target_deg': 'Zadany kąt',
                          'raw_vibration_suppressed_for_bandwidth': 'Drgania pominięte'}
        tile_label = compact_labels.get(key, BUTTON_LABELS.get(key, METRIC_LABELS.get(key, key)))
        self.name = tk.Label(self, text=tile_label,
                             background='#f3f8f7', foreground='#627c80',
                             font=('Segoe UI', 7 if compact else 8), anchor='w', padx=0, pady=0)
        self.name.pack(fill='x')
        self.value = tk.Label(self, background='#f3f8f7', foreground=theme.INK,
                              font=('Segoe UI', 8 if compact else 9, 'bold'), anchor='w', justify='left', padx=0, pady=0)
        self.value.pack(fill='x')
        for widget in (self, self.name, self.value):
            if on_select:
                widget.bind('<Button-1>', self._clicked)
            if on_scroll:
                for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    widget.bind(event, on_scroll)
        if on_select:
            self.bind('<Return>', self._clicked)
            self.bind('<space>', self._clicked)
        def resize_label(event):
            wraplength = max(60, event.width - 4)
            if str(event.widget.cget('wraplength')) != str(wraplength):
                event.widget.configure(wraplength=wraplength)
                if on_layout:
                    on_layout()
        self.name.bind('<Configure>', resize_label)

    def set_inline(self, inline):
        if self.inline == inline:
            return
        self.inline = inline
        self.name.pack_forget()
        self.value.pack_forget()
        if inline:
            self.value.pack(side='right', anchor='e')
            self.name.pack(side='left', fill='x', expand=True)
        else:
            self.name.pack(fill='x')
            self.value.pack(fill='x')

    def set_dense(self, dense):
        self.configure(padx=2 if dense else 5, pady=0 if dense else 1)
        self.name.configure(font=('Segoe UI', 7 if dense else 8))
        self.value.configure(font=('Segoe UI', 8 if dense else 9, 'bold'))

    def _clicked(self, event=None):
        if self._on_select:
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
    def __init__(self, master, device_id, on_select, on_select_device, *, compact=False, on_scroll=None,
                 metric_selectable=True, on_layout=None):
        super().__init__(master, style='Surface.TFrame', padding=(5, 3, 5, 3) if compact else (9, 6, 9, 7),
                         relief='solid', borderwidth=1)
        self.device_id = device_id
        self.on_select = on_select
        self.compact = compact
        self.metric_selectable = metric_selectable
        self.on_layout = on_layout
        self.on_scroll = on_scroll
        self.tiles = {}
        header = ttk.Frame(self, style='Surface.TFrame')
        header.pack(fill='x')
        header.columnconfigure(0, weight=1)
        self.title = ttk.Label(header, style='SurfaceTitle.TLabel', cursor='hand2')
        if compact:
            self.title.configure(font=('Segoe UI', 9, 'bold'))
        self.title.grid(row=0, column=0, sticky='ew')
        self.title.bind('<Button-1>', lambda event: on_select_device(device_id))
        def resize_text(event):
            wraplength = max(80, event.width - 4)
            if str(event.widget.cget('wraplength')) != str(wraplength):
                event.widget.configure(wraplength=wraplength)
                if self.on_layout:
                    self.on_layout()
        self.title.bind('<Configure>', resize_text)
        self.device_status = tk.StringVar(master=self)
        self.status_label = ttk.Label(header, textvariable=self.device_status, style='SurfaceMuted.TLabel',
                                      font=('Segoe UI', 8 if compact else 9, 'bold'), anchor='center', padding=(4, 1))
        self.status_label.grid(row=0, column=1, sticky='e', padx=(4, 0))
        self.freshness = tk.StringVar(master=self)
        detail_row = ttk.Frame(self, style='Surface.TFrame')
        self.detail_row = detail_row
        detail_row.pack(fill='x', pady=(0, 1) if compact else (1, 4))
        self.detail = tk.StringVar(master=self)
        self.detail_label = ttk.Label(detail_row, textvariable=self.detail, style='SurfaceMuted.TLabel',
                                      font=('Segoe UI', 7 if compact else 8))
        self.detail_label.pack(side='left')
        self.freshness_label = ttk.Label(detail_row, textvariable=self.freshness, style='SurfaceMuted.TLabel',
                                         font=('Segoe UI', 8))
        self.ml_summary = tk.StringVar(master=self)
        self.ml_display = tk.StringVar(master=self)
        self.ml_label = ttk.Label(self, textvariable=self.ml_display, style='SurfaceMuted.TLabel',
                                  font=('Segoe UI', 7 if compact else 8, 'bold'))
        self.ml_label.bind('<Configure>', lambda event: resize_text(event) if not self.dense else None)
        self.grid_frame = ttk.Frame(self, style='Surface.TFrame')
        self.grid_frame.pack(fill='both', expand=True)
        self.metric_columns = 3
        self._metric_rows = 0
        self._metric_layout_signature = None
        self.inline_metrics = False
        self.dense = compact
        # Sześć jednostek pozwala równo rozciągnąć ostatni, niepełny wiersz.
        self.grid_frame.columnconfigure(tuple(range(6)), weight=1, uniform='metrics')
        self.grid_frame.bind('<Configure>', self._resize_metrics)
        self.empty = ttk.Label(self.grid_frame, text='Brak parametrów', style='SurfaceMuted.TLabel')
        if on_scroll:
            for widget in (self, header, self.title, self.status_label, detail_row, self.detail_label,
                           self.freshness_label, self.ml_label, self.grid_frame, self.empty):
                for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    widget.bind(event, on_scroll)

    def _resize_metrics(self, event):
        columns = 2 if event.width < 400 else 3
        inline = event.width >= 250
        # Histereza zapobiega przełączaniu układu przy granicznej szerokości.
        dense = self.compact or event.width < (530 if self.dense else 520)
        if columns == self.metric_columns and inline == self.inline_metrics and dense == self.dense:
            return
        self.metric_columns = columns
        self.inline_metrics = inline
        self.dense = dense
        self.configure(padding=(5, 2, 5, 2) if dense else (9, 6, 9, 7))
        self.title.configure(font=('Segoe UI', 9 if dense else 10, 'bold'))
        self.status_label.configure(font=('Segoe UI', 8 if dense else 9, 'bold'))
        self.detail_label.configure(font=('Segoe UI', 7 if dense else 8))
        self.ml_label.configure(font=('Segoe UI', 7 if dense else 8, 'bold'))
        if self.ml_summary.get():
            self.ml_display.set(self.ml_summary.get().split(' · wynik', 1)[0] if dense else self.ml_summary.get())
            self._place_ml_label()
        for tile in self.tiles.values():
            tile.set_dense(dense)
        self._layout_metrics()
        if self.on_layout:
            self.on_layout()

    def _layout_metrics(self):
        signature = (tuple(self.tiles), self.metric_columns, self.inline_metrics, self.dense)
        if signature == self._metric_layout_signature:
            return
        self._metric_layout_signature = signature
        count = len(self.tiles)
        rows = (count + self.metric_columns - 1) // self.metric_columns
        for row in range(max(self._metric_rows, rows)):
            self.grid_frame.rowconfigure(row, weight=1 if row < rows else 0)
        self._metric_rows = rows
        for index, tile in enumerate(self.tiles.values()):
            row, position = divmod(index, self.metric_columns)
            row_count = min(self.metric_columns, count - row * self.metric_columns)
            span = 6 // row_count
            tile.set_inline(self.inline_metrics)
            tile.grid(row=row, column=position * span, columnspan=span,
                      sticky='nsew', padx=1, pady=0 if self.dense else 1)

    def _place_ml_label(self):
        if self.ml_label.winfo_manager():
            self.ml_label.pack_forget()
        if self.dense:
            self.ml_label.configure(wraplength=0)
            self.ml_label.pack(in_=self.detail_row, side='right', padx=(3, 0))
        else:
            self.ml_label.pack(fill='x', anchor='w', before=self.grid_frame, pady=(0, 3))

    def update_record(self, record, current, selected_metric=None, *, available=True):
        self.title.configure(text=device_title(self.device_id, record))
        self.freshness.set('BRAK DANYCH' if not available else 'AKTUALNE DANE' if current else 'DANE ARCHIWALNE')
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
            self.ml_display.set(f'ML: {label_pl}' if self.dense else self.ml_summary.get())
            self.ml_label.configure(foreground=ml_color)
            if not self.ml_label.winfo_manager():
                self._place_ml_label()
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
                callback = (lambda metric, device=self.device_id: self.on_select(device, metric)) if self.metric_selectable else None
                self.tiles[key] = MetricTile(self.grid_frame, key, callback,
                                             compact=self.dense, on_scroll=self.on_scroll, on_layout=self.on_layout)
            tile = self.tiles[key]
            tile.update_value(value, key == selected_metric)
        self._layout_metrics()
        if metrics:
            self.empty.grid_remove()
        else:
            self.empty.grid(row=0, column=0, sticky='w')
