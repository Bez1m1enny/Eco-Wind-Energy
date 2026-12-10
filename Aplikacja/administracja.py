"""Wybór serwera API dla Eco-Wind."""
import threading
from queue import Empty, Queue
import tkinter as tk
from tkinter import messagebox, ttk

from project_paths import PROJECT_ROOT, prepare_imports
prepare_imports()

import telemetry_settings as settings
from telemetry_api import fetch_telemetry
import ui_theme as theme
from lokalny_model import LOCAL_URL
from report_cleanup import delete_reports
import report_settings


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
        reports = ttk.LabelFrame(body, text='Tworzenie raportów', padding=10)
        reports.pack(fill='x', pady=(2, 8))
        ttk.Label(reports, text='Nowy raport historii pomiarów co:').pack(side='left', padx=(0, 8))
        try:
            interval = report_settings.load_interval()
        except ValueError:
            interval = report_settings.DEFAULT_INTERVAL
        self.report_interval = tk.StringVar(value=report_settings.seconds_to_minutes(interval))
        ttk.Entry(reports, textvariable=self.report_interval, width=10).pack(side='left')
        ttk.Label(reports, text='minut').pack(side='left', padx=8)
        ttk.Button(reports, text='Zapisz czas', command=self.save_report_interval).pack(side='left', padx=(4, 0))
        cleanup = ttk.LabelFrame(body, text='Usuń', padding=10)
        cleanup.pack(fill='x', pady=(2, 0))
        self.delete_buttons = []
        for category, label in (('all', 'Usuń wszystkie raporty'),
                                ('history', 'Usuń historię pomiarów'),
                                ('incidents', 'Usuń incydenty')):
            button = ttk.Button(cleanup, text=label,
                                command=lambda selected=category: self.clear_reports(selected))
            button.pack(side='left', padx=(0, 8))
            self.delete_buttons.append(button)
        self.delete_reports_button = self.delete_buttons[0]
        self.refresh(self.config_data['selected'])

    def save_report_interval(self):
        try:
            seconds = report_settings.save_interval(report_settings.minutes_to_seconds(self.report_interval.get()))
        except (ValueError, OSError) as exc:
            messagebox.showerror('Nie zapisano ustawień raportów', str(exc), parent=self)
            return
        minutes = report_settings.seconds_to_minutes(seconds)
        self.report_interval.set(minutes)
        self.status.set(f'Zapisano czas raportu: {minutes} min. Zmiana nastąpi przy kolejnym odczycie.')

    def destroy(self):
        report_timer = getattr(self, '_report_timer', None)
        if report_timer is not None:
            try:
                self.after_cancel(report_timer)
            except tk.TclError:
                pass
            self._report_timer = None
        super().destroy()

    def clear_reports(self, category='all'):
        labels = {'all': ('Usuń wszystkie raporty', 'raporty historii pomiarów, incydentów i rejestr zdarzeń'),
                  'history': ('Usuń historię pomiarów', 'raporty historii pomiarów'),
                  'incidents': ('Usuń incydenty', 'raporty incydentów i rejestr zdarzeń')}
        title, description = labels[category]
        warning = (' Raporty incydentów są także źródłem danych do treningu ML.'
                   if category in ('all', 'incidents') else '')
        confirmed = messagebox.askyesno(
            title,
            f'Trwale usunąć zapisane {description}?\n\n'
            'Jeżeli SCADA działa, kolejne raporty będą zapisywane nadal; '
            'mogą zawierać próbki pozostające w pamięci.' + warning, parent=self,
        )
        if not confirmed:
            return
        for button in self.delete_buttons:
            button.configure(state='disabled')
        self.status.set('Usuwanie raportów…')
        self._report_results = Queue()

        def work():
            try:
                self._report_results.put(delete_reports(category=category))
            except Exception as exc:
                self._report_results.put((0, [f'{type(exc).__name__}: {exc}']))

        threading.Thread(target=work, name='report-cleanup').start()
        self._report_timer = self.after(100, self._poll_report_cleanup)

    def _poll_report_cleanup(self):
        self._report_timer = None
        try:
            deleted, errors = self._report_results.get_nowait()
        except Empty:
            self._report_timer = self.after(100, self._poll_report_cleanup)
            return
        for button in self.delete_buttons:
            button.configure(state='normal')
        if errors:
            self.status.set(f'Usunięto raporty: {deleted}. Niektórych plików nie udało się usunąć.')
            details = '\n'.join(errors[:5])
            if len(errors) > 5:
                details += f'\n… i jeszcze {len(errors) - 5} błędów.'
            messagebox.showwarning('Nie usunięto wszystkich raportów',
                                   f'Usunięto plików: {deleted}.\n\n{details}', parent=self)
        else:
            self.status.set(f'Usunięto raporty: {deleted}.')
            messagebox.showinfo('Raporty usunięte', f'Usunięto plików: {deleted}.', parent=self)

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
