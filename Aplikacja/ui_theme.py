"""Kolory i style interfejsu aplikacji Eco-Wind."""
from tkinter import ttk

BACKGROUND = '#eff4f5'
SURFACE = '#ffffff'
INK = '#172f39'
MUTED = '#657b82'
BORDER = '#dce7e8'
ACCENT = '#087e78'
ACCENT_DARK = '#066760'
HEADER = '#102e36'
CHART_BG = '#f8fbfb'


def configure(root):
    style = ttk.Style(root)
    if 'clam' in style.theme_names():
        style.theme_use('clam')
    root.configure(background=BACKGROUND)
    style.configure('.', font=('Segoe UI', 10), background=BACKGROUND, foreground=INK)
    style.configure('TFrame', background=BACKGROUND)
    style.configure('TLabel', background=BACKGROUND, foreground=INK)
    style.configure('Header.TFrame', background=HEADER)
    style.configure('Header.TLabel', background=HEADER, foreground='#ffffff')
    style.configure('HeaderMuted.TLabel', background=HEADER, foreground='#acc7c7', font=('Segoe UI', 9))
    style.configure('Brand.TLabel', background=HEADER, foreground='#ffffff', font=('Segoe UI', 20, 'bold'))
    style.configure('Eyebrow.TLabel', background=HEADER, foreground='#65d6c5', font=('Segoe UI', 9, 'bold'))
    style.configure('Surface.TFrame', background=SURFACE)
    style.configure('Surface.TLabel', background=SURFACE, foreground=INK)
    style.configure('SurfaceMuted.TLabel', background=SURFACE, foreground=MUTED, font=('Segoe UI', 9))
    style.configure('SurfaceTitle.TLabel', background=SURFACE, foreground=INK, font=('Segoe UI', 11, 'bold'))
    style.configure('Surface.TLabelframe', background=SURFACE, bordercolor=BORDER, relief='solid', borderwidth=1)
    style.configure('Surface.TLabelframe.Label', background=SURFACE, foreground=INK, font=('Segoe UI', 10, 'bold'))
    style.configure('TLabelframe', background=BACKGROUND, bordercolor=BORDER, relief='solid', borderwidth=1)
    style.configure('TLabelframe.Label', background=BACKGROUND, foreground=INK, font=('Segoe UI', 10, 'bold'))
    style.configure('Metric.TLabel', font=('Segoe UI', 12, 'bold'), foreground=INK)
    style.configure('Muted.TLabel', foreground=MUTED, font=('Segoe UI', 9))
    style.configure('TButton', padding=(12, 7), background=SURFACE, foreground=INK,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, relief='solid')
    style.map('TButton', background=[('active', '#e6f2f0'), ('disabled', '#eef2f2')],
              foreground=[('disabled', '#98a9ad')])
    style.configure('Accent.TButton', font=('Segoe UI', 10, 'bold'), background=ACCENT,
                    foreground='#ffffff', bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
    style.map('Accent.TButton', background=[('active', ACCENT_DARK), ('disabled', '#a6ceca')],
              foreground=[('disabled', '#f3f8f7')])
    style.configure('TNotebook', background=BACKGROUND, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure('TNotebook.Tab', width=19, padding=(10, 5), background='#e1ebeb',
                    foreground=MUTED, borderwidth=0, anchor='center', font=('Segoe UI', 10, 'bold'))
    style.map('TNotebook.Tab',
              background=[('selected', ACCENT), ('active', '#d4e8e5')],
              foreground=[('selected', '#ffffff')],
              padding=[('selected', (10, 5)), ('!selected', (10, 5))],
              expand=[('selected', (0, 0, 0, 0)), ('!selected', (0, 0, 0, 0))],
              lightcolor=[('selected', ACCENT)], darkcolor=[('selected', ACCENT)],
              bordercolor=[('selected', ACCENT)])
    style.configure('Treeview', background=SURFACE, fieldbackground=SURFACE, foreground=INK,
                    rowheight=27, borderwidth=0, font=('Segoe UI', 9))
    style.map('Treeview', background=[('selected', '#d5efea')], foreground=[('selected', '#084c47')])
    style.configure('Treeview.Heading', background='#edf4f4', foreground='#506970',
                    relief='flat', font=('Segoe UI', 9, 'bold'), padding=(5, 6))
    style.map('Treeview.Heading', background=[('active', '#e2eeee')])
    style.configure('TEntry', fieldbackground=SURFACE, foreground=INK, bordercolor=BORDER, padding=5)
    style.configure('TCombobox', fieldbackground=SURFACE, foreground=INK, bordercolor=BORDER, padding=3)
    style.configure('TCheckbutton', background=BACKGROUND, foreground=INK)
    style.configure('Vertical.TScrollbar', background='#d0dede', troughcolor=BACKGROUND,
                    bordercolor=BACKGROUND, arrowcolor=MUTED)
    return style
