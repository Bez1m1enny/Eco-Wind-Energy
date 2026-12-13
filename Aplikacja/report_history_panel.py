"""Zakładka do przeglądania zapisanych raportów historii pomiarów."""
import json
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import ttk

from report_history import list_reports, load_report


class ReportHistoryPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(10, 9, 10, 8))
        self._reports = {}
        self._request_id = 0
        self._results = Queue()
        self._poll_timer = None

        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 7))
        ttk.Button(toolbar, text='↻  Odśwież', style='Accent.TButton',
                   command=self.refresh).pack(side='left')
        self.status = tk.StringVar(value='Oczekiwanie na raporty.')
        ttk.Label(toolbar, textvariable=self.status, style='Muted.TLabel',
                  wraplength=950).pack(side='left', padx=12)

        content = ttk.Panedwindow(self, orient='vertical')
        content.pack(fill='both', expand=True)
        list_frame = ttk.Frame(content)
        preview_frame = ttk.Frame(content)
        content.add(list_frame, weight=1)
        content.add(preview_frame, weight=2)

        columns = ('modified', 'device', 'name')
        self.tree = ttk.Treeview(list_frame, columns=columns, show='headings',
                                 selectmode='browse', height=8)
        self.tree.tag_configure('anomaly', foreground='#b42318', background='#fff1f0')
        self.tree.heading('modified', text='Ostatnia modyfikacja')
        self.tree.heading('device', text='Urządzenie')
        self.tree.heading('name', text='Plik raportu')
        self.tree.column('modified', width=165, minwidth=145, stretch=False)
        self.tree.column('device', width=210, minwidth=130, stretch=False)
        self.tree.column('name', width=520, minwidth=220)
        scrollbar = ttk.Scrollbar(list_frame, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self._select_report)

        ttk.Label(preview_frame, text='Podgląd raportu', style='SurfaceTitle.TLabel').pack(anchor='w', pady=(8, 4))
        text_frame = ttk.Frame(preview_frame)
        text_frame.pack(fill='both', expand=True)
        self.preview = tk.Text(text_frame, wrap='none', state='disabled',
                               font=('Consolas', 9), relief='solid', borderwidth=1)
        preview_scrollbar = ttk.Scrollbar(text_frame, orient='vertical', command=self.preview.yview)
        self.preview.configure(yscrollcommand=preview_scrollbar.set)
        self.preview.pack(side='left', fill='both', expand=True)
        preview_scrollbar.pack(side='right', fill='y')
        self._poll_timer = self.after(100, self._poll_results)
        self.after_idle(self.refresh)

    def destroy(self):
        if self._poll_timer is not None:
            try:
                self.after_cancel(self._poll_timer)
            except tk.TclError:
                pass
            self._poll_timer = None
        super().destroy()

    def _poll_results(self):
        self._poll_timer = None
        while True:
            try:
                result = self._results.get_nowait()
            except Empty:
                break
            if result[0] == 'reports':
                _, request_id, reports, errors = result
                self._show_reports(request_id, reports, errors)
            else:
                _, request_id, report, rows, errors = result
                self._show_report(request_id, report, rows, errors)
        if self.winfo_exists():
            self._poll_timer = self.after(100, self._poll_results)

    def _set_preview(self, text):
        self.preview.configure(state='normal')
        self.preview.delete('1.0', 'end')
        self.preview.insert('1.0', text)
        self.preview.configure(state='disabled')

    def refresh(self):
        self._request_id += 1
        request_id = self._request_id
        self._reports.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._set_preview('')
        self.status.set('Wczytywanie listy raportów…')

        def work():
            reports, errors = list_reports()
            self._results.put(('reports', request_id, reports, errors))

        threading.Thread(target=work, name='report-history-list', daemon=True).start()

    def _show_reports(self, request_id, reports, errors):
        if request_id != self._request_id:
            return
        self._reports = {}
        for index, report in enumerate(reports):
            item_id = str(index)
            self._reports[item_id] = report
            self.tree.insert('', 'end', iid=item_id,
                             values=(report['modified_at'], report['device'], report['name']),
                             tags=('anomaly',) if report.get('has_anomaly') else ())
        if errors:
            self.status.set(f'Raportów: {len(reports)}. Błędy skanowania: {len(errors)}.')
            self._set_preview('\n'.join(errors))
        else:
            self.status.set(f'Znalezione raporty historii pomiarów: {len(reports)}.')
            if not reports:
                self._set_preview('Brak zapisanych raportów historii pomiarów.')

    def _select_report(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            return
        report = self._reports.get(selection[0])
        if report is None:
            return
        self._request_id += 1
        request_id = self._request_id
        self.status.set(f'Wczytywanie: {report["name"]}…')
        self._set_preview('Wczytywanie raportu…')

        def work():
            try:
                rows, errors = load_report(report['path'])
            except (OSError, UnicodeError, ValueError) as exc:
                rows, errors = [], [f'Nie udało się odczytać raportu: {exc}']
            self._results.put(('report', request_id, report, rows, errors))

        threading.Thread(target=work, name='report-history-preview', daemon=True).start()

    def _show_report(self, request_id, report, rows, errors):
        if request_id != self._request_id:
            return
        content = '\n\n'.join(json.dumps(row, ensure_ascii=False, indent=2) for row in rows)
        if not content:
            content = 'Brak poprawnych wpisów w tym raporcie.'
        if errors:
            content += '\n\nBłędy odczytu:\n' + '\n'.join(errors)
        self._set_preview(content)
        status = f'{report["name"]} • odczytów: {len(rows)}'
        if errors:
            status += f' • błędy: {len(errors)}'
        self.status.set(status)
