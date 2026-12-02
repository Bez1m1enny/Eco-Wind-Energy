"""Wybór serwera API dla Eco-Wind."""
import threading
import subprocess
import sys
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from project_paths import PROJECT_ROOT, prepare_imports
prepare_imports()

import telemetry_settings as settings
from telemetry_api import fetch_telemetry
import ui_theme as theme
from lokalny_model import LOCAL_NAME, LOCAL_URL, SCENARIOS, DEVICES, available_scenarios, load_config, save_config


class AdminApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Eco-Wind · administracja źródeł danych')
        self.geometry('850x790')
        self.minsize(720, 690)
        theme.configure(self)
        try:
            self.config_data = settings.load_settings()
        except ValueError as exc:
            self.config_data = {'selected': 'Domyślny', 'servers': {'Domyślny': settings.DEFAULT_URL}}
            messagebox.showwarning('Błąd konfiguracji', str(exc) + '\nZapisanie wyboru zastąpi uszkodzony plik.', parent=self)
        self.config_data, _ = settings.with_local_profile(self.config_data, LOCAL_URL)
        header = ttk.Frame(self, style='Header.TFrame', padding=20)
        header.pack(fill='x')
        ttk.Label(header, text='ECO-WIND  /  ADMINISTRACJA', style='Eyebrow.TLabel').pack(anchor='w')
        ttk.Label(header, text='Serwery telemetryczne', style='Brand.TLabel').pack(anchor='w')
        body = ttk.Frame(self, padding=20)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='Wybierz adres API, z którego główna aplikacja pobiera telemetrię scenariusza 7.',
                  style='Muted.TLabel', wraplength=760).pack(anchor='w', pady=(0, 10))
        self.listbox = tk.Listbox(body, height=6, exportselection=False, font=('Segoe UI', 10),
                                  relief='solid', borderwidth=1, activestyle='none')
        self.listbox.pack(fill='x')
        self.listbox.bind('<<ListboxSelect>>', self.choose)
        form = ttk.Frame(body)
        form.pack(fill='x', pady=(12, 4))
        form.columnconfigure(1, weight=1)
        self.name = tk.StringVar()
        self.url = tk.StringVar()
        for row, label, var in ((0, 'Nazwa serwera', self.name), (1, 'Pełny adres API', self.url)):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=4)
            ttk.Entry(form, textvariable=var).grid(row=row, column=1, sticky='ew', pady=4)
        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=6)
        ttk.Button(buttons, text='Zapisz i wybierz', style='Accent.TButton', command=self.save).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text='Sprawdź połączenie', command=self.test).pack(side='left', padx=6)
        ttk.Button(buttons, text='Usuń wybrany', command=self.remove).pack(side='left', padx=6)
        self.status = tk.StringVar()
        ttk.Label(body, textvariable=self.status, wraplength=760, style='Muted.TLabel').pack(anchor='w', pady=10)
        simulator = ttk.LabelFrame(body, text='Lokalny symulator telemetrii', padding=10)
        simulator.pack(fill='x', pady=(2, 0))
        simulator.columnconfigure(1, weight=1)
        self.sim_scenario = tk.StringVar()
        self.sim_device = tk.StringVar()
        ttk.Label(simulator, text='Scenariusz').grid(row=0, column=0, sticky='w', padx=(0, 10), pady=3)
        self.sim_scenario_box = ttk.Combobox(simulator, textvariable=self.sim_scenario,
                                             values=list(SCENARIOS.values()), state='readonly')
        self.sim_scenario_box.grid(row=0, column=1, sticky='ew', pady=3)
        ttk.Label(simulator, text='Urządzenie').grid(row=1, column=0, sticky='w', padx=(0, 10), pady=3)
        self.sim_device_box = ttk.Combobox(simulator, textvariable=self.sim_device,
                                           values=list(DEVICES.values()), state='readonly')
        self.sim_device_box.grid(row=1, column=1, sticky='ew', pady=3)
        self.sim_device_box.bind('<<ComboboxSelected>>', self._sync_sim_scenarios)
        sim_actions = ttk.Frame(simulator)
        sim_actions.grid(row=2, column=0, columnspan=2, sticky='w', pady=(5, 0))
        ttk.Button(sim_actions, text='Zastosuj scenariusz', command=self.apply_simulation).pack(side='left', padx=(0, 6))
        ttk.Button(sim_actions, text='Wybierz lokalne API', command=self.select_local).pack(side='left', padx=(0, 6))
        ttk.Button(sim_actions, text='Uruchom symulator', command=self.launch_simulator).pack(side='left')
        self.sim_current = tk.StringVar()
        ttk.Label(simulator, textvariable=self.sim_current, style='Muted.TLabel', wraplength=730).grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))
        self.sim_status = tk.StringVar()
        ttk.Label(simulator, textvariable=self.sim_status, style='Muted.TLabel', wraplength=730).grid(row=4, column=0, columnspan=2, sticky='w')
        try:
            config = load_config()
            self.sim_scenario.set(SCENARIOS[config['scenario']])
            self.sim_device.set(DEVICES[config['device_id']])
        except ValueError as exc:
            self.sim_scenario.set(SCENARIOS['normal'])
            self.sim_device.set(DEVICES['wt_01_node'])
            self.sim_status.set(str(exc))
        self._sync_sim_scenarios()
        self.refresh(self.config_data['selected'])
        self.refresh_simulation()

    def _sync_sim_scenarios(self, _event=None):
        device_id = next((key for key, label in DEVICES.items() if label == self.sim_device.get()), 'wt_01_node')
        labels = [SCENARIOS[key] for key in available_scenarios(device_id)]
        self.sim_scenario_box.configure(values=labels)
        if self.sim_scenario.get() not in labels:
            self.sim_scenario.set(SCENARIOS['normal'])

    def refresh_simulation(self):
        try:
            config = load_config()
            self.sim_current.set('Aktywny: ' + SCENARIOS[config['scenario']] + ' • ' + DEVICES[config['device_id']])
        except ValueError as exc:
            self.sim_current.set(str(exc))
        self._simulation_timer = self.after(500, self.refresh_simulation)

    def destroy(self):
        timer = getattr(self, '_simulation_timer', None)
        if timer is not None:
            try:
                self.after_cancel(timer)
            except tk.TclError:
                pass
            self._simulation_timer = None
        super().destroy()

    def apply_simulation(self):
        try:
            scenario = next(key for key, value in SCENARIOS.items() if value == self.sim_scenario.get())
            device = next(key for key, value in DEVICES.items() if value == self.sim_device.get())
            save_config(scenario, device)
            self.sim_current.set('Aktywny: ' + self.sim_scenario.get() + ' • ' + self.sim_device.get())
            self.sim_status.set('Zmiana dotyczy lokalnego symulatora.')
        except (OSError, ValueError, StopIteration) as exc:
            messagebox.showerror('Nie zapisano scenariusza', str(exc) or 'Wybierz scenariusz i urządzenie.', parent=self)

    def select_local(self):
        try:
            # Nie zastępuj istniejącego profilu użytkownika o tej samej nazwie.
            data = {'selected': '', 'servers': dict(self.config_data['servers'])}
            name, number = LOCAL_NAME, 2
            while name in data['servers'] and data['servers'][name] != LOCAL_URL:
                name = f'{LOCAL_NAME} ({number})'
                number += 1
            data['servers'][name] = LOCAL_URL
            data['selected'] = name
            settings.save_settings(data)
            self.config_data = data
            self.refresh(name)
            self.sim_status.set('Wybrano lokalne API. SCADA uruchomi symulator automatycznie.')
        except (ValueError, OSError) as exc:
            messagebox.showerror('Nie wybrano symulatora', str(exc), parent=self)

    def launch_simulator(self):
        try:
            script_dir = Path(__file__).resolve().parent
            subprocess.Popen([sys.executable, str(script_dir / 'symulator_lokalny.py')], cwd=PROJECT_ROOT,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.sim_status.set('Uruchamianie lokalnego symulatora w osobnym oknie…')
        except OSError as exc:
            messagebox.showerror('Nie uruchomiono symulatora', str(exc), parent=self)

    def refresh(self, selected):
        self.listbox.delete(0, 'end')
        self.names = list(self.config_data['servers'])
        for name in self.names:
            mark = '  • AKTYWNY' if name == self.config_data['selected'] else ''
            self.listbox.insert('end', name + mark)
        if selected in self.names:
            self.listbox.selection_set(self.names.index(selected))
            self.choose()
        self.status.set('Aktywny serwer: ' + self.config_data['selected'])

    def choose(self, _event=None):
        selection = self.listbox.curselection()
        if selection:
            name = self.names[selection[0]]
            self.name.set(name)
            self.url.set(self.config_data['servers'][name])

    def save(self):
        try:
            name = self.name.get().strip()
            if not name:
                raise ValueError('Podaj nazwę serwera.')
            data = {'selected': name, 'servers': dict(self.config_data['servers'])}
            data['servers'][name] = settings.validate_url(self.url.get())
            settings.save_settings(data)
            self.config_data = data
            self.refresh(name)
            self.status.set('Zapisano wybór. Główna aplikacja zmieni źródło przy następnym odświeżeniu.')
        except (ValueError, OSError) as exc:
            messagebox.showerror('Nie zapisano serwera', str(exc), parent=self)

    def remove(self):
        selection = self.listbox.curselection()
        if not selection:
            return
        name = self.names[selection[0]]
        if name == self.config_data['selected']:
            messagebox.showinfo('Aktywny serwer', 'Najpierw wybierz inny serwer.', parent=self)
            return
        data = {'selected': self.config_data['selected'], 'servers': dict(self.config_data['servers'])}
        del data['servers'][name]
        try:
            settings.save_settings(data)
            self.config_data = data
            self.refresh(data['selected'])
        except (ValueError, OSError) as exc:
            messagebox.showerror('Nie usunięto serwera', str(exc), parent=self)

    def test(self):
        try:
            url = settings.validate_url(self.url.get())
        except ValueError as exc:
            messagebox.showerror('Nieprawidłowy adres', str(exc), parent=self)
            return
        self.status.set('Sprawdzanie połączenia…')
        def work():
            try:
                result = fetch_telemetry(url)
                message = f"Połączenie działa. Urządzenia w odpowiedzi: {len(result['data'])}."
            except Exception as exc:
                message = f'Połączenie nie powiodło się: {exc}'
            try:
                self.after(0, lambda: self.status.set(message))
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()


if __name__ == '__main__':
    AdminApp().mainloop()
