def pick_files(title="Select files to send"):
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askopenfilenames(parent=root, title=title)
        return [str(path) for path in selected]
    finally:
        root.destroy()


def pick_directory(title="Select destination folder"):
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askdirectory(parent=root, title=title, mustexist=True)
        return str(selected) if selected else None
    finally:
        root.destroy()
