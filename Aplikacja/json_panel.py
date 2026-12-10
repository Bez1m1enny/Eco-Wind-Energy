"""Karty JSON wszystkich urządzeń, aktualizowane po każdym odczycie."""
import json
import tkinter as tk
from tkinter import ttk

from devices import DEVICE_ORDER
from telemetry_tiles import device_title
import ui_theme as theme


class JsonDeviceCard(ttk.Frame):
    def __init__(self, master, device_id, on_scroll=None):
        super().__init__(master, style='Surface.TFrame', padding=6, relief='solid', borderwidth=1)
        self.device_id = device_id
        self.last_text = None
        header = ttk.Frame(self, style='Surface.TFrame')
        header.pack(fill='x')
        self.title = ttk.Label(header, style='SurfaceTitle.TLabel')
        self.title.pack(side='left', fill='x', expand=True)
        self.freshness = tk.StringVar(master=self)
        self.status = ttk.Label(header, textvariable=self.freshness, style='SurfaceMuted.TLabel')
        self.status.pack(side='right')
        body = ttk.Frame(self, style='Surface.TFrame')
        body.pack(fill='both', expand=True, pady=(4, 0))
        scroll = ttk.Scrollbar(body, orient='vertical')
        scroll.pack(side='right', fill='y')
        self.text = tk.Text(body, height=1, width=1, wrap='word', state='disabled',
                            background='#17323a', foreground='#d8eeea', selectbackground='#316c68',
                            relief='flat', borderwidth=0, padx=8, pady=6,
                            font=('Consolas', 9), yscrollcommand=scroll.set)
        scroll.configure(command=self.text.yview)
        self.text.pack(fill='both', expand=True)
        if on_scroll:
            for widget in (self, header, self.title, self.status, body):
                for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    widget.bind(event, on_scroll)

    def update_record(self, record, current, *, available=True):
        self.title.configure(text=device_title(self.device_id, record))
        self.freshness.set('BRAK DANYCH' if not available else 'AKTUALNE' if current else 'ARCHIWALNE')
        content = json.dumps(record, ensure_ascii=False, indent=2)
        if content == self.last_text:
            return
        position = self.text.yview()[0]
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', content)
        self.text.configure(state='disabled')
        self.text.yview_moveto(position)
        self.last_text = content


class JsonPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(10, 9))
        ttk.Label(self, text='Dane urządzeń / JSON', style='Metric.TLabel').pack(anchor='w', pady=(0, 5))
        container = ttk.Frame(self)
        container.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(container, highlightthickness=0, background=theme.BACKGROUND)
        self.scrollbar = ttk.Scrollbar(container, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._show_scrollbar)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.grid_frame = ttk.Frame(self.canvas)
        self.window = self.canvas.create_window((0, 0), window=self.grid_frame, anchor='nw')
        self.grid_frame.columnconfigure((0, 1, 2), weight=1, uniform='json_cards')
        self.grid_frame.bind('<Configure>', self._fit_grid)
        self.canvas.bind('<Configure>', self._resize_grid)
        for widget in (self.canvas, self.grid_frame):
            widget.bind('<MouseWheel>', self._scroll)
            widget.bind('<Button-4>', self._scroll)
            widget.bind('<Button-5>', self._scroll)
        self.cards = {}
        self.empty = ttk.Label(self.grid_frame, text='Oczekiwanie na dane urządzeń', style='Muted.TLabel')
        self.empty.grid(row=0, column=0, sticky='w', padx=4, pady=8)

    def _resize_grid(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self._fit_grid()

    def _fit_grid(self, _event=None):
        height = max(self.canvas.winfo_height(), self.grid_frame.winfo_reqheight())
        if int(float(self.canvas.itemcget(self.window, 'height') or 0)) != height:
            self.canvas.itemconfigure(self.window, height=height)
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _show_scrollbar(self, first, last):
        self.scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side='right', fill='y', before=self.canvas)

    def _scroll(self, event):
        steps = -1 if event.num == 4 or event.delta > 0 else 1
        self.canvas.yview_scroll(steps, 'units')
        return 'break'

    def update_records(self, records, current_ids):
        display_ids = DEVICE_ORDER
        for device_id in self.cards.keys() - set(display_ids):
            self.cards.pop(device_id).destroy()
        for index, device_id in enumerate(display_ids):
            if device_id not in self.cards:
                self.cards[device_id] = JsonDeviceCard(self.grid_frame, device_id, self._scroll)
            card = self.cards[device_id]
            self.grid_frame.rowconfigure(index // 3, weight=1, uniform='json_cards')
            card.grid(row=index // 3, column=index % 3, sticky='nsew', padx=3, pady=3)
            available = device_id in records
            card.update_record(records.get(device_id, {}), device_id in current_ids, available=available)
        if display_ids:
            self.empty.grid_remove()
        else:
            self.empty.grid()
