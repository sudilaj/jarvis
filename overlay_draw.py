"""Draws rings, underlines and small notes on top of the screen: its own tiny process, CPU only, click-through, never takes the focus.

pointer.py starts it and writes one JSON line per drawing to its stdin:
  {"marks": [{"kind": "ring|under|tick", "box": [l, t, r, b], "label": "...", "color": "#4fb3ff"}], "seconds": 12}
An empty "marks" wipes the screen. It closes itself when stdin closes or after a minute without a drawing."""
import ctypes
import json
import queue
import random
import sys
import threading
import time

INK = "#0b1420"


def layout(marks: list[dict], screen: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """The smallest window that holds every mark and its note, kept on the screen: (left, top, right, bottom)."""
    l = min(m["box"][0] for m in marks) - 40
    t = min(m["box"][1] for m in marks) - 90
    r = max(m["box"][2] for m in marks) + 40
    b = max(m["box"][3] for m in marks) + 40
    if any(m.get("label") for m in marks):
        l, r, t, b = l - 340, r + 340, t - 60, b + 170
    x, y, w, h = screen
    return max(x, l), max(y, t), min(x + w, r), min(y + h, b)


def stroke(kind: str, box, rnd=random.random) -> list[tuple[float, float]]:
    """The points of one hand-drawn line."""
    import math
    l, t, r, b = box
    if kind == "under":
        n = 14
        return [(l + (r - l) * i / n, b + 4 + 2.2 * math.sin(i * 1.3) * (0.6 + rnd() * .4)) for i in range(n + 1)]
    if kind == "tick":
        s = min(26, max(12, b - t))
        x, y = r + 10, (t + b) / 2
        return [(x, y), (x + s * .35, y + s * .4), (x + s, y - s * .6)]
    cx, cy, rx, ry = (l + r) / 2, (t + b) / 2, (r - l) / 2 + 9, (b - t) / 2 + 9
    rx, ry = max(rx, 16), max(ry, 14)
    p = 2 if rx < ry * 3 else 3.4  # wide things get a flatter loop, like a pen would draw
    out = []
    for i in range(49):  # a little more than once round, so the ends cross
        a = -2.2 + i / 46 * 2 * math.pi
        k = 1 + 0.02 * math.sin(i * .7)
        ca, sa = math.cos(a), math.sin(a)
        out.append((cx + rx * k * math.copysign(abs(ca) ** (2 / p), ca), cy + ry * k * math.copysign(abs(sa) ** (2 / p), sa)))
    return out


def _tile(pts, color: str):
    """One line as a smooth picture: (left, top, image)."""
    from PIL import Image, ImageDraw
    k, pad = 3, 8
    x0, y0 = int(min(p[0] for p in pts)) - pad, int(min(p[1] for p in pts)) - pad
    w, h = int(max(p[0] for p in pts)) + pad - x0, int(max(p[1] for p in pts)) + pad - y0
    big = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    q = [((x - x0) * k, (y - y0) * k) for x, y in pts]
    for col, width in ((INK, 7), (color, 4)):
        d.line(q, fill=col, width=width * k, joint="curve")
        r = width * k / 2
        for x, y in (q[0], q[-1]):
            d.ellipse((x - r, y - r, x + r, y + r), fill=col)
    return x0, y0, big.resize((w, h), Image.LANCZOS)


def _note(img, m: dict, x0: int, y0: int) -> None:
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("segoeui.ttf", 17)
    except OSError:
        font = ImageFont.load_default(17)
    lines, cur = [], ""
    for word in str(m["label"]).split():  # at most about 300 pixels wide
        if cur and d.textlength(cur + " " + word, font=font) > 300:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    text = "\n".join(lines + [cur])
    q = d.multiline_textbbox((0, 0), text, font=font, spacing=4)
    w, h = q[2], q[3]
    l, t, r, b = m["box"][0] - x0, m["box"][1] - y0, m["box"][2] - x0, m["box"][3] - y0
    W, H = img.size
    x = min(max(12, l), W - w - 14)
    y = b + 24 if b + 24 + h + 12 < H else t - h - 28
    if y < 8:  # as tall as the screen: put it beside the thing
        y, x = max(10, (t + b - h) / 2), r + 28 if r + 28 + w < W else max(12, l - w - 28)
    d.rounded_rectangle((x - 10, y - 6, x + w + 10, y + h + 8), 8, fill=INK, outline=m.get("color", "#4fb3ff"), width=1)
    d.multiline_text((x, y), text, fill="white", font=font, spacing=4)


class Glass:
    """A see-through window made to never be active: clicks go through it and the program you're in keeps the keyboard.
    (Tk's windows took the focus when they appeared, which closes an open menu.)"""

    def __init__(self):
        from ctypes import wintypes as w
        self.u, self.g, k = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
        u, g, P = self.u, self.g, ctypes.c_void_p
        u.CreateWindowExW.restype = u.GetDC.restype = g.CreateCompatibleDC.restype = g.CreateDIBSection.restype = g.SelectObject.restype = k.GetModuleHandleW.restype = P
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [P] * 4
        k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        u.GetDC.argtypes, u.ReleaseDC.argtypes, u.ShowWindow.argtypes = [P], [P, P], [P, ctypes.c_int]
        u.SetWindowPos.argtypes = [P, P] + [ctypes.c_int] * 4 + [w.UINT]
        u.UpdateLayeredWindow.argtypes = [P, P, P, P, P, P, w.DWORD, P, w.DWORD]
        g.CreateCompatibleDC.argtypes = g.DeleteDC.argtypes = g.DeleteObject.argtypes = [P]
        g.SelectObject.argtypes, g.CreateDIBSection.argtypes = [P, P], [P, P, w.UINT, P, P, w.DWORD]
        # layered, click-through, not in the taskbar, never active, on top. "Static" is a window class Windows always has.
        self.h = u.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x08000000 | 0x8, "Static", "", 0x80000000, 0, 0, 1, 1, None, None, k.GetModuleHandleW(None), None)

    def show(self, img, x: int, y: int) -> None:
        import numpy as np
        from ctypes import wintypes as w
        a = np.asarray(img, dtype=np.uint16)
        al = a[..., 3:]
        out = np.concatenate([(a[..., 2::-1] * al + 127) // 255, al], axis=2).astype(np.uint8)  # Windows wants BGR already mixed with the see-throughness
        H, W = out.shape[:2]
        head = (ctypes.c_uint32 * 10)(40, W, (-H) & 0xffffffff, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        screen = self.u.GetDC(None)
        mem = self.g.CreateCompatibleDC(screen)
        bmp = self.g.CreateDIBSection(mem, head, 0, ctypes.byref(bits), None, 0)
        old = self.g.SelectObject(mem, bmp)
        try:
            data = out.tobytes()
            ctypes.memmove(bits, data, len(data))
            self.u.UpdateLayeredWindow(self.h, screen, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(W, H)), mem, ctypes.byref(w.POINT(0, 0)), 0,
                                       (ctypes.c_ubyte * 4)(0, 0, 255, 1), 2)
        finally:
            self.g.SelectObject(mem, old)
            self.g.DeleteObject(bmp)
            self.g.DeleteDC(mem)
            self.u.ReleaseDC(None, screen)
        self.u.ShowWindow(self.h, 4)  # shown without becoming active
        self.u.SetWindowPos(self.h, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # above menus too

    def hide(self) -> None:
        self.u.ShowWindow(self.h, 0)

    def pump(self) -> None:
        from ctypes import wintypes as w
        m = w.MSG()
        while self.u.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
            self.u.DispatchMessageW(ctypes.byref(m))


def main() -> None:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    # All loaded before the reading thread starts: a library that loads while a thread waits on stdin hangs for good on Windows
    import numpy  # noqa: F401
    from PIL import Image, ImageDraw, ImageFont  # noqa: F401
    ImageDraw.Draw(Image.new("RGBA", (4, 4))).text((0, 0), "a", font=ImageFont.load_default(17))
    screen = tuple(ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    todo: queue.Queue = queue.Queue()

    def read() -> None:
        for line in sys.stdin.buffer:
            try:
                todo.put(json.loads(line))
            except ValueError:
                pass
        todo.put(None)
    threading.Thread(target=read, daemon=True).start()
    glass, end, last = Glass(), 0.0, time.time()

    def wait(seconds: float) -> bool:
        """False = something new came in, so stop drawing this one."""
        until = time.time() + seconds
        while time.time() < until:
            glass.pump()
            time.sleep(0.01)
        return todo.empty()

    def draw(d: dict) -> float:
        marks = [m for m in d.get("marks", []) if len(m.get("box", [])) == 4][:12]
        if not marks:
            glass.hide()
            return 0.0
        l, t, r, b = layout(marks, screen)
        done = Image.new("RGBA", (max(1, r - l), max(1, b - t)), (0, 0, 0, 0))
        for m in marks:
            pts = stroke(m.get("kind", "ring"), m["box"])
            step = max(3, len(pts) // 9)
            for n in range(step + 1, len(pts) + step, step):
                now = done.copy()
                x, y, tile = _tile(pts[:n], m.get("color", "#4fb3ff"))
                now.paste(tile, (x - l, y - t), tile)
                glass.show(now, l, t)
                if not wait(0.022):
                    return time.time() + 1
            done = now
            if m.get("label"):
                _note(done, m, l, t)
                glass.show(done, l, t)
            if not wait(0.1):
                return time.time() + 1
        return time.time() + float(d.get("seconds", 12))

    while True:
        try:
            d = todo.get(timeout=0.04)
            if d is None:
                return
            last, end = time.time(), draw(d)
        except queue.Empty:
            pass
        glass.pump()
        if end and time.time() > end:
            glass.hide()
            end = 0.0
        if not end and time.time() - last > 60:
            return


if __name__ == "__main__":
    main()
