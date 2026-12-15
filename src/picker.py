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
