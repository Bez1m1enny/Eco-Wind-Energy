"""Lokalny serwer symulowanej telemetrii z prostym panelem sterowania."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import parse_qs, urlsplit

from project_paths import prepare_imports
prepare_imports()

import ui_theme as theme
from lokalny_model import SCENARIOS, DEVICES, available_scenarios, LocalTelemetryModel, load_config, save_config, reset_config
from local_identity import SERVICE_ID, is_local_simulator
from local_tls import server_context
from devices import DEVICE_ORDER


class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, model):
        if address[0] != '127.0.0.1':
            raise ValueError('Symulator może nasłuchiwać tylko na 127.0.0.1.')
        self.model = model
        super().__init__(address, TelemetryHandler)
        try:
            self.socket = server_context().wrap_socket(self.socket, server_side=True)
        except Exception:
            self.server_close()
            raise

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class TelemetryHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path == '/api/identity':
            body = json.dumps({'service': SERVICE_ID, 'version': 1}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parts.path != '/api/telemetry':
            self.send_error(404)
            return
        if parse_qs(parts.query).get('scenario') != ['scenariusz_7']:
            self.send_error(400, 'Nieprawidłowy scenariusz')
            return
        try:
            body = json.dumps(self.server.model.snapshot(), ensure_ascii=False, allow_nan=False).encode('utf-8')
            code = 200
        except (OSError, ValueError, TypeError) as exc:
            body = json.dumps({'status': 'error', 'message': str(exc)}, ensure_ascii=False).encode('utf-8')
            code = 503
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ScenarioTile(tk.Frame):
    LABELS = {
        'normal': ('Praca normalna', 'Dane bazowe'),
        'gearbox_overheat': ('Przegrzanie\nprzekładni', 'Wzrost temp. oleju'),
        'generator_overheat': ('Przegrzanie\ngeneratora', 'Wzrost temperatury'),
        'pitch_fault': ('Usterka\nustawiania łopat', 'Zablokowany kąt'),
        'grid_disconnect': ('Odłączenie\nod sieci', 'Zatrzymanie turbiny'),
        'telemetry_replay': ('Powtarzanie\nodczytów', 'Stare dane'),
        'telemetry_spoof': ('Fałszowanie\ndanych', 'Błędny odczyt'),
        'telemetry_drop': ('Usuwanie\nodczytów', 'Brak parametrów'),
        'failure': ('Zanik\nzasilania', 'Brak mocy farmy'),
        'communication_failure': ('Awaria\nłączności', 'Brak łącza'),
    }

    def __init__(self, master, key, on_select, *, description=None):
        super().__init__(master, highlightthickness=1, takefocus=True, padx=4, pady=2, cursor='hand2')
        self.key = key
        self.on_select = on_select
        self.enabled = True
        self.selected = False
        title, default_description = self.LABELS[key]
        self.description_text = description or default_description
        self.title = tk.Label(self, text=title, font=('Segoe UI', 8, 'bold'), anchor='w', justify='left', padx=0, pady=0)
        self.title.pack(fill='x')
        self.description = tk.Label(self, text=self.description_text, font=('Segoe UI', 7), anchor='w', justify='left', padx=0, pady=0)
        self.description.pack(fill='x')
        def resize_text(event):
            wraplength = max(25, event.width - 6)
            if str(event.widget.cget('wraplength')) != str(wraplength):
                event.widget.configure(wraplength=wraplength)
        self.title.bind('<Configure>', resize_text)
        self.description.bind('<Configure>', resize_text)
        for widget in (self, self.title, self.description):
            widget.bind('<Button-1>', self._click)
        self.bind('<Return>', self._click)
        self.bind('<space>', self._click)
        self.render(selected=False, enabled=True)

    def _click(self, _event=None):
        self.invoke()
        return 'break'

    def invoke(self):
        if self.enabled:
            self.focus_set()
            self.on_select(self.key)

    def render(self, *, selected, enabled):
        self.enabled, self.selected = enabled, selected
        background = '#e0f3ef' if selected and enabled else theme.SURFACE if enabled else '#eef2f2'
        foreground = theme.ACCENT_DARK if selected and enabled else theme.INK if enabled else '#98a9ad'
        border = theme.ACCENT if selected and enabled else theme.BORDER
        self.configure(background=background, highlightbackground=border, highlightcolor=border,
                       cursor='hand2' if enabled else 'arrow')
        self.title.configure(bg=background, fg=foreground)
        self.description.configure(bg=background, fg=theme.MUTED if enabled else '#a7b5b8',
                                   text=('Niedostępny' if not enabled else
                                         'Aktywny' if selected else self.description_text))


class DeviceScenarioCard(tk.Frame):
    """Kafelek urządzenia zawierający wybór jego scenariuszy."""
    def __init__(self, master, device_id, on_scenario):
        super().__init__(master, background=theme.SURFACE, highlightthickness=2,
                         highlightbackground=theme.BORDER, padx=6, pady=5)
        self.device_id = device_id
        self.header = tk.Label(self, text=DEVICES[device_id], bg=theme.SURFACE, fg=theme.INK,
                               font=('Segoe UI', 10, 'bold'), anchor='w')
        self.header.pack(fill='x')
        self.status = tk.StringVar(master=self, value='Oczekiwanie na konfigurację')
        self.status_label = tk.Label(self, textvariable=self.status, bg=theme.SURFACE, fg=theme.MUTED,
                                     font=('Segoe UI', 8), anchor='w')
        self.status_label.pack(fill='x', pady=(2, 4))
        choices = tk.Frame(self, bg=theme.SURFACE)
        choices.pack(fill='both', expand=True)
        choices.columnconfigure((0, 1, 2), weight=1, uniform='scenariocolumn')
        self.scenario_tiles = {}
        available = available_scenarios(device_id)
        for row in range((len(available) + 2) // 3):
            choices.rowconfigure(row, weight=1, uniform='scenarios')
        for index, key in enumerate(available):
            station_descriptions = {'telemetry_replay': 'Stare dane stacji', 'telemetry_spoof': 'Zaniżona moc',
                                    'telemetry_drop': 'Moc i turbiny'}
            description = station_descriptions.get(key) if device_id == 'substation_gw' else None
            tile = ScenarioTile(choices, key, lambda choice, device=device_id: on_scenario(choice, device),
                                description=description)
            tile.grid(row=index // 3, column=index % 3, sticky='nsew', padx=2, pady=2)
            self.scenario_tiles[key] = tile
    def render_active(self, config):
        active = config['scenarios'].get(self.device_id, 'normal')
        if active != 'normal':
            self.status.set('Aktywny: ' + ScenarioTile.LABELS[active][0].replace('\n', ' '))
            self.status_label.configure(fg=theme.ACCENT_DARK)
        else:
            self.status.set('Praca normalna')
            self.status_label.configure(fg=theme.MUTED)


class LocalSimulatorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Eco-Wind · lokalny symulator telemetrii')
        self.geometry('1120x760')
        self.minsize(950, 700)
        theme.configure(self)
        self.server = None
        self._server_thread = None
        self.model = None
        self._session_started = False
        header = ttk.Frame(self, style='Header.TFrame', padding=(20, 8))
        header.pack(fill='x')
        ttk.Label(header, text='ECO-WIND  /  LOKALNA SYMULACJA', style='Eyebrow.TLabel').pack(anchor='w')
        ttk.Label(header, text='Generator telemetrii', style='Brand.TLabel').pack(anchor='w')
        body = ttk.Frame(self, padding=(20, 10, 20, 12))
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='Kliknij scenariusz urządzenia. Każde urządzenie może działać niezależnie.',
                  style='Muted.TLabel', wraplength=1000).pack(anchor='w', pady=(0, 4))
        self.server_status = tk.StringVar(master=self, value='Uruchamianie serwera…')
        ttk.Label(body, textvariable=self.server_status, style='Muted.TLabel', wraplength=1000).pack(anchor='w')
        tiles_heading = ttk.Frame(body)
        tiles_heading.pack(fill='x', pady=(0, 3))
        ttk.Label(tiles_heading, text='Urządzenia', style='Metric.TLabel').pack(side='left')
        tiles_container = ttk.Frame(body)
        tiles_container.pack(fill='both', expand=True, pady=(0, 8))
        self.device_canvas = tk.Canvas(tiles_container, highlightthickness=0, background=theme.BACKGROUND)
        scrollbar = ttk.Scrollbar(tiles_container, orient='vertical', command=self.device_canvas.yview)
        scrollbar.pack(side='right', fill='y')
        self.device_canvas.configure(yscrollcommand=scrollbar.set)
        self.device_canvas.pack(side='left', fill='both', expand=True)
        tiles = ttk.Frame(self.device_canvas)
        window = self.device_canvas.create_window((0, 0), window=tiles, anchor='nw')
        tiles.columnconfigure((0, 1, 2), weight=1, uniform='device')
        tiles.bind('<Configure>', lambda _event: self.device_canvas.configure(scrollregion=self.device_canvas.bbox('all')))
        self.device_canvas.bind('<Configure>', lambda event: self.device_canvas.itemconfigure(window, width=event.width))
        self.device_tiles = {}
        for index, device_id in enumerate(DEVICE_ORDER):
            tile = DeviceScenarioCard(tiles, device_id, self.select_scenario)
            tile.grid(row=index // 3, column=index % 3, sticky='nsew', padx=4, pady=4)
            self.device_tiles[device_id] = tile
        def bind_scroll(widget):
            for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                widget.bind(event, self._scroll_devices, add='+')
            for child in widget.winfo_children():
                bind_scroll(child)
        bind_scroll(self.device_canvas)
        self.current = tk.StringVar(master=self)
        ttk.Label(body, textvariable=self.current, wraplength=1000).pack(anchor='w', pady=(0, 4))
        controls = ttk.Frame(body)
        controls.pack(anchor='w', pady=(8, 0))
        ttk.Button(controls, text='Uruchom serwer', command=self.start_server).pack(side='left', padx=(0, 6))
        ttk.Button(controls, text='Zatrzymaj serwer', command=self.stop_server).pack(side='left')
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.start_server()
        self.refresh_status()

    def _scroll_devices(self, event):
        steps = -1 if event.num == 4 or event.delta > 0 else 1
        self.device_canvas.yview_scroll(steps, 'units')
        return 'break'

    def select_scenario(self, scenario, device):
        try:
            if not (self.server is not None and self._server_thread is not None and self._server_thread.is_alive()) and not is_local_simulator():
                raise RuntimeError('Serwer symulatora nie działa. Uruchom serwer i spróbuj ponownie.')
            save_config(scenario, device)
            self.refresh_current()
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror('Nie uruchomiono scenariusza', str(exc), parent=self)

    def refresh_current(self):
        try:
            config = load_config()
            count = len(config['scenarios'])
            self.current.set(f'Urządzenia z aktywnym scenariuszem: {count}')
            for device_id, card in self.device_tiles.items():
                card.render_active(config)
                active = config['scenarios'].get(device_id, 'normal')
                for key, tile in card.scenario_tiles.items():
                    tile.render(selected=key == active, enabled=True)
        except ValueError as exc:
            self.current.set(str(exc))
            for tile in self.device_tiles.values():
                tile.status.set('Nieznany aktywny scenariusz')

    def refresh_status(self):
        self.refresh_current()
        self._status_timer = self.after(500, self.refresh_status)

    def start_server(self):
        if self.server is not None:
            return
        model = None
        server = None
        try:
            model = LocalTelemetryModel()
            server = LocalHTTPServer(('127.0.0.1', 8765), model)
            if not self._session_started:
                reset_config()
        except (OSError, ValueError, RuntimeError) as exc:
            if server is not None:
                server.server_close()
            if is_local_simulator():
                self.model = model
                self._session_started = True
                self.server_status.set('Serwer symulatora już działa • można zmieniać scenariusz.')
            else:
                self.server_status.set('Nie udało się uruchomić serwera: ' + str(exc))
            return
        self.model, self.server = model, server
        self._server_thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
        self._server_thread.start()
        self._session_started = True
        self.server_status.set('Serwer lokalny działa • 127.0.0.1:8765')

    def stop_server(self):
        server, self.server = self.server, None
        self._server_thread = None
        if server:
            server.shutdown()
            server.server_close()
            self.server_status.set('Serwer lokalny zatrzymany.')
        elif is_local_simulator():
            self.server_status.set('Serwer pozostaje pod kontrolą SCADA lub innego okna.')
        else:
            self.server_status.set('Serwer lokalny nie działa.')

    def close(self):
        timer = getattr(self, '_status_timer', None)
        if timer is not None:
            self.after_cancel(timer)
            self._status_timer = None
        self.stop_server()
        self.destroy()
        for card in self.device_tiles.values():
            for tile in card.scenario_tiles.values():
                tile.on_select = None
        self.device_tiles.clear()


if __name__ == '__main__':
    LocalSimulatorApp().mainloop()
