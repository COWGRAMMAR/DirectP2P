def _enable_dpi_awareness():
    import ctypes
    import sys

    # DPI awareness must be set before Tk starts, or dialogs render blurry on high-DPI Windows.
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def pick_files(title="Select files to send"):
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
                ("Images", "*.jpg *.jpeg *.png *.gif *.bmp *.webp"),
                ("All files", "*.*"),
            ],
        )
        return [str(path) for path in selected]
    finally:
        root.destroy()


def pick_directory(title="Select destination folder"):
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
