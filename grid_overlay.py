"""The numbered mouse grid: its own tiny process (CPU only), click-through, gone after 25 s.
pythonw grid_overlay.py left top width height columns rows"""
import ctypes
import sys
import tkinter as tk

ctypes.windll.shcore.SetProcessDpiAwareness(2)
x, y, w, h, cols, rows = map(int, sys.argv[1:7])
root = tk.Tk()
root.overrideredirect(True)
root.attributes("-topmost", True, "-transparentcolor", "#010203", "-alpha", 0.8)
root.geometry(f"{w}x{h}+{x}+{y}")
c = tk.Canvas(root, width=w, height=h, bg="#010203", highlightthickness=0)
c.pack()
cw, ch = w / cols, h / rows
for i in range(cols + 1):
    c.create_line(i * cw, 0, i * cw, h, fill="#4fb3ff")
for j in range(rows + 1):
    c.create_line(0, j * ch, w, j * ch, fill="#4fb3ff")
size = max(9, min(22, int(ch / 4)))
for j in range(rows):
    for i in range(cols):
        n, px, py = j * cols + i + 1, (i + .5) * cw, (j + .5) * ch
        c.create_rectangle(px - size, py - size * .8, px + size, py + size * .8, fill="#0b1a2a", outline="")
        c.create_text(px, py, text=str(n), fill="white", font=("Segoe UI", size, "bold"))
root.update_idletasks()
hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)  # layered, click-through, tool, no focus
root.after(25000, root.destroy)
root.mainloop()
