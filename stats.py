"""Usage stats: every Gemini call (by feature, with tokens), plus Jarvis's own CPU/RAM and the graphics card.

- install() wraps google-genai's generate_content once per process, so every caller is counted automatically,
  labelled by the module that made the call (brain, web_search, chat_reply, research...).
- start_sampler() (Jarvis only) writes one resource sample a minute. nvidia-smi is read every 5 minutes.
- Files: %LOCALAPPDATA%\\Jarvis\\stats\\YYYY-MM-DD.json (counters) and samples-YYYY-MM-DD.jsonl. Kept 14 days.
- summary() is what the dashboard's Lab page shows.
"""
import ctypes
import json
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import date, datetime, timedelta

import config

DIR = config.APPDATA_DIR / "stats"
KEEP_DAYS = 14
# paid-tier prices per million tokens (the free key costs nothing; this shows what it would cost)
PRICE_IN, PRICE_OUT = 0.10, 0.40
BACKGROUND = {"research", "monitors", "coach", "briefing", "semindex", "mcp_client", "memory", "self_review"}
_lock = threading.Lock()
_installed = False


def _day_file(d: date | None = None):
    return DIR / f"{(d or date.today()).isoformat()}.json"


def _load_day(d: date | None = None) -> dict:
    try:
        return json.loads(_day_file(d).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"gemini": {}, "tokens_in": 0, "tokens_out": 0, "errors": 0}


def count_gemini(kind: str, tokens_in: int = 0, tokens_out: int = 0, error: bool = False, calls: int = 1) -> None:
    with _lock:
        d = _load_day()
        d["gemini"][kind] = d["gemini"].get(kind, 0) + calls
        d["tokens_in"] = d.get("tokens_in", 0) + int(tokens_in or 0)
        d["tokens_out"] = d.get("tokens_out", 0) + int(tokens_out or 0)
        d["errors"] = d.get("errors", 0) + (1 if error else 0)
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = _day_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(_day_file())


def calls_today(kinds=None) -> int:
    g = _load_day().get("gemini", {})
    return sum(v for k, v in g.items() if kinds is None or k in kinds)


def _caller_kind() -> str:
    f = sys._getframe(2)
    while f:
        mod = f.f_globals.get("__name__", "")
        if mod and not mod.startswith(("google", "stats", "concurrent", "threading", "cloud")):
            return mod.rsplit(".", 1)[-1]
        f = f.f_back
    return "other"


def install() -> None:
    """Count every Gemini request made in this process."""
    global _installed
    if _installed:
        return
    try:
        from google.genai import models
    except Exception:
        return
    orig = models.Models.generate_content

    def counted(self, *a, **kw):
        kind = getattr(_tls, "kind", "") or _caller_kind()
        try:
            r = orig(self, *a, **kw)
        except Exception:
            count_gemini(kind, error=True)
            raise
        u = getattr(r, "usage_metadata", None)
        count_gemini(kind, getattr(u, "prompt_token_count", 0) or 0, getattr(u, "candidates_token_count", 0) or 0)
        return r

    models.Models.generate_content = counted
    _installed = True


_tls = threading.local()


class label:
    """with stats.label("research"): ...  - name the feature for calls made inside (cloud.py uses this)."""
    def __init__(self, kind):
        self.kind = kind

    def __enter__(self):
        self.old = getattr(_tls, "kind", "")
        _tls.kind = self.kind

    def __exit__(self, *a):
        _tls.kind = self.old


# ------------------------------------------------------------------ resource samples (Jarvis process)
class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def _proc_numbers():
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    h = k32.GetCurrentProcess()
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
    ft = [wintypes.FILETIME() for _ in range(4)]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.GetProcessTimes(h, *[ctypes.byref(x) for x in ft])
    cpu = sum((x.dwHighDateTime << 32 | x.dwLowDateTime) for x in ft[2:]) / 1e7
    return pmc.WorkingSetSize / 2**20, cpu


def _gpu() -> dict:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,power.draw,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                             creationflags=0x08000000).stdout.strip().splitlines()[0]
        name, used, total, util, power, temp = [x.strip() for x in out.split(",")]
        num = lambda s: float(s) if s.replace(".", "", 1).isdigit() else None
        return {"name": name, "vram_used": num(used), "vram_total": num(total), "util": num(util), "watts": num(power), "temp": num(temp)}
    except Exception:
        return {}


def _sampler() -> None:
    last_cpu, last_t, n, gpu = None, None, 0, {}
    while True:
        try:
            rss, cpu = _proc_numbers()
            now = time.time()
            pct = round(100 * (cpu - last_cpu) / (now - last_t) / (ctypes.windll.kernel32.GetActiveProcessorCount(0xFFFF) or 1), 2) \
                if last_cpu is not None else None
            last_cpu, last_t = cpu, now
            if n % 5 == 0:
                gpu = _gpu()
            n += 1
            row = {"t": now, "rss_mb": round(rss), "cpu_pct": pct, **({"gpu": gpu} if gpu else {})}
            DIR.mkdir(parents=True, exist_ok=True)
            with open(DIR / f"samples-{date.today().isoformat()}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            if n % 60 == 1:
                _cleanup()
        except Exception as exc:
            print(f"[stats] sample failed: {exc}")
        time.sleep(60)


def _cleanup() -> None:
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    for p in DIR.glob("*.json*"):
        stem = p.stem.replace("samples-", "")
        if stem < cutoff:
            try:
                p.unlink()
            except OSError:
                pass


def start_sampler() -> None:
    threading.Thread(target=_sampler, daemon=True, name="stats").start()


# ------------------------------------------------------------------ dashboard summary
def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def summary(days: int = 7) -> dict:
    import activity
    since = time.time() - days * 86400
    rows = [r for r in activity.read(config.HISTORY_FILE) if r.get("ts", 0) >= since and r.get("heard")]
    lat = [r["latency_ms"] / 1000 for r in rows if r.get("latency_ms")]
    by_brain = {}
    for r in rows:
        b = r.get("brain") or "none"
        by_brain.setdefault(b, []).append(r.get("latency_ms", 0) / 1000)
    daily = []
    for i in range(days - 1, -1, -1):
        d = date.today() - timedelta(days=i)
        g = _load_day(d)
        cmds = [r for r in rows if datetime.fromtimestamp(r["ts"]).date() == d]
        daily.append({"day": d.isoformat(), "commands": len(cmds), "gemini": sum(g["gemini"].values()),
                      "by_kind": g["gemini"], "tokens_in": g.get("tokens_in", 0), "tokens_out": g.get("tokens_out", 0),
                      "errors": g.get("errors", 0)})
    tin = sum(d["tokens_in"] for d in daily)
    tout = sum(d["tokens_out"] for d in daily)
    samples = []
    try:
        with open(DIR / f"samples-{date.today().isoformat()}.jsonl", encoding="utf-8") as f:
            samples = [json.loads(x) for x in f.read().splitlines()[-1440:] if x.strip()]
    except OSError:
        pass
    cpu = [s["cpu_pct"] for s in samples if s.get("cpu_pct") is not None]
    rss = [s["rss_mb"] for s in samples]
    gpu = next((s["gpu"] for s in reversed(samples) if s.get("gpu")), {})
    return {
        "days": days, "commands": len(rows),
        "median_s": round(_pct(lat, .5), 1) if lat else None, "p90_s": round(_pct(lat, .9), 1) if lat else None,
        "by_brain": {b: {"n": len(v), "median_s": round(_pct(v, .5), 1)} for b, v in sorted(by_brain.items(), key=lambda x: -len(x[1]))},
        "daily": daily, "gemini_today": daily[-1]["gemini"], "gemini_limit": 500,
        "cost_usd": round(tin / 1e6 * PRICE_IN + tout / 1e6 * PRICE_OUT, 4),
        "cpu_avg": round(sum(cpu) / len(cpu), 2) if cpu else None, "cpu_max": max(cpu) if cpu else None,
        "ram_mb": rss[-1] if rss else None, "ram_max": max(rss) if rss else None, "gpu": gpu,
    }
