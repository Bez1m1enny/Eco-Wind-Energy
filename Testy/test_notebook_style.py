"""Wygląd i geometria zakładek przy zmianie aktywnego widoku."""
import tkinter as tk
from tkinter import ttk
import unittest

import ui_theme


class NotebookStyleTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Interfejs Tk jest niedostępny: {exc}')
        self.root.attributes('-alpha', 0)
        self.root.geometry('700x400')
        self.style = ui_theme.configure(self.root)
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill='both', expand=True)
        self.notebook.add(ttk.Frame(self.notebook), text='Telemetria API')
        self.notebook.add(ttk.Frame(self.notebook), text='Połączenie MQTT')
        self.addCleanup(self.root.destroy)

    def tab_extents(self, y):
        extents = {0: [], 1: []}
        for x in range(500):
            try:
                index = self.notebook.index(f'@{x},{y}')
            except tk.TclError:
                continue
            if index in extents:
                extents[index].append(x)
        return {key: (min(value), max(value)) for key, value in extents.items() if value}

    def test_tabs_have_equal_unchanging_size_and_selected_color(self):
        layouts = []
        for selected in (0, 1):
            self.notebook.select(selected)
            self.root.update()
            top = self.tab_extents(2)
            middle = self.tab_extents(20)
            self.assertEqual(top, middle)
            self.assertEqual(set(middle), {0, 1})
            self.assertEqual(middle[0][1] - middle[0][0], middle[1][1] - middle[1][0])
            layouts.append(middle)
        self.assertEqual(layouts[0], layouts[1])
        self.assertEqual(self.style.lookup('TNotebook.Tab', 'background', ('selected',)), ui_theme.ACCENT)
        self.assertEqual(self.style.lookup('TNotebook.Tab', 'foreground', ('selected',)), '#ffffff')
        self.assertEqual(str(self.style.lookup('TNotebook.Tab', 'anchor')), 'center')


if __name__ == '__main__':
    unittest.main()
