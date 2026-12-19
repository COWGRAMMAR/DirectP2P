def _enable_dpi_awareness():
    import ctypes
    import sys

    # DPI awareness must be set before Tk starts, or dialogs render blurry on high-DPI Windows.
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


import os


def _require_display():
    if os.name != "nt" and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        raise RuntimeError("no display available; type the path directly")


def pick_files(title="Select files to send"):
    _require_display()
    import tkinter as tk
    from tkinter import filedialog

    _enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askopenfilenames(
            parent=root,
            title=title,
            filetypes=[
                ("All files", "*.*"),
                ("Images", "*.jpg *.jpeg *.png *.gif *.bmp *.webp"),
            ],
        )
        return [str(path) for path in selected]
    finally:
        root.destroy()


def pick_directory(title="Select destination folder"):
    _require_display()
    import tkinter as tk
    from tkinter import filedialog

    _enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askdirectory(parent=root, title=title, mustexist=True)
        return str(selected) if selected else None
    finally:
        root.destroy()
