"""Research reports: "research the best budget 1440p monitors" -> a cited report, made in the background.

1. Gemini plans 4-6 searches (1 request).
2. DuckDuckGo results are fetched for each (no AI), then the best ~10 pages are read (5,000 characters each).
3. Gemini writes the report with [n] citations and a 2-3 sentence spoken summary (1 request).
So a report costs 2 Gemini requests, from the background allowance. Saved as .md and .html in
%LOCALAPPDATA%\\Jarvis\\research\\; the dashboard's Lab page lists them. When it's ready Jarvis says the summary
(and sends it to Telegram if linked). Esc doesn't stop it; "stop the research" does.
"""
import html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import config

DIR = config.APPDATA_DIR / "research"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DesktopAssistant/1.0"}
MAX_PAGES = 10
PAGE_CHARS = 5000
_job = {"topic": "", "stage": "", "stop": False, "t": 0.0}


def _get(url: str, timeout: float = 6) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        if "html" not in r.headers.get("Content-Type", "html") and "text" not in r.headers.get("Content-Type", ""):
            return ""
        return r.read(1_500_000).decode("utf-8", "replace")


def search(query: str, n: int = 6) -> list[dict]:
    """DuckDuckGo Lite: [{title, url, snippet}] (no API key)."""
    body = _get("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query}))
    out = []
    links = re.findall(r"<a[^>]+href=['\"]([^'\"]+)['\"][^>]*class=['\"]result-link['\"][^>]*>(.*?)</a>", body, re.S)
    if not links:  # attribute order varies
        links = [(re.search(r"href=['\"]([^'\"]+)", a).group(1), t) for a, t in
                 re.findall(r"(<a[^>]*class=['\"]result-link['\"][^>]*>)(.*?)</a>", body, re.S) if "href" in a]
    snippets = [_clean(s) for s in re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", body, re.S)]
    for i, (href, title) in enumerate(links):
        if "uddg=" in href:
            href = urllib.parse.unquote(re.search(r"uddg=([^&]+)", href).group(1))
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http") or "duckduckgo.com" in href:
            continue
        out.append({"title": _clean(title), "url": href, "snippet": snippets[i] if i < len(snippets) else ""})
        if len(out) >= n:
            break
    return out


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<.*?>", " ", s or ""))).strip()


def page_text(url: str) -> str:
    raw = _get(url)
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>", " ", raw)
    m = re.search(r"(?is)<(article|main)[^>]*>(.*?)</\1>", raw)
    return _clean(m.group(2) if m and len(m.group(2)) > 1500 else raw)[:PAGE_CHARS]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "report"


LIVE = config.APPDATA_DIR / "research_status.json"  # so the dashboard (another process) sees progress


def _set(stage: str) -> None:
    _job["stage"] = stage
    try:
        import activity
        activity.write_json_atomic(LIVE, {"topic": _job["topic"], "stage": stage, "t": time.time()})
    except Exception:
        pass
    print(f"[research] {stage}")


def run(topic: str, announce: bool = True) -> dict:
    """The whole job (blocking). Returns {"summary", "path"} or raises cloud.Unavailable."""
    import cloud
    _job.update(topic=topic, stop=False, t=time.time())
    _set("planning")
    plan = cloud.ask_json(
        f"Today is {datetime.now():%d %B %Y}. Plan web research on: {topic}\n"
        'Reply JSON: {"queries": [4 to 6 short, varied search queries], "focus": "one line on what a great answer covers"}',
        kind="research")
    queries = [q for q in (plan.get("queries") or [])[:6] if isinstance(q, str)] or [topic]
    _set(f"searching ({len(queries)} searches)")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda q: _safe(search, q), queries))
    seen, hits = set(), []
    for res in zip(*[r + [None] * (6 - len(r)) for r in results]):  # interleave: best result of each search first
        for h in res:
            if h and h["url"] not in seen and not re.search(r"\.(pdf|jpg|png|mp4|zip)$", h["url"], re.I):
                seen.add(h["url"])
                hits.append(h)
    if _job["stop"]:
        raise RuntimeError("stopped")
    _set(f"reading {min(len(hits), MAX_PAGES)} pages")
    with ThreadPoolExecutor(5) as pool:
        texts = list(pool.map(lambda h: _safe(page_text, h["url"]) or h["snippet"], hits[:MAX_PAGES]))
    sources = [(h, t) for h, t in zip(hits, texts) if len(t) > 200] or [(h, h["snippet"]) for h in hits[:MAX_PAGES]]
    if not sources:
        raise RuntimeError("no pages could be read")
    if _job["stop"]:
        raise RuntimeError("stopped")
    _set("writing the report")
    block = "\n\n".join(f"[{i + 1}] {h['title']} ({h['url']})\n{t}" for i, (h, t) in enumerate(sources))
    report = cloud.ask(
        f"Today is {datetime.now():%d %B %Y}. Write a research report on: {topic}\nGoal: {plan.get('focus', '')}\n\n"
        f"SOURCES:\n{block}\n\nRules: use ONLY these sources; cite claims with [n]; markdown with short sections, a "
        "comparison table if useful, and a 'Bottom line' section. Note disagreements and anything you couldn't confirm. "
        "Start with exactly one line: 'SUMMARY: <2-3 plain spoken sentences with the main answer>'.",
        kind="research", max_tokens=2600, temperature=0.3)
    m = re.match(r"\s*SUMMARY:\s*(.+?)\n", report)
    summary = m.group(1).strip() if m else re.sub(r"[#*|\[\]0-9]", "", report)[:300]
    summary = re.sub(r"\s*\[\d+(?:\s*[,-]\s*\d+)*\]", "", summary).strip()  # citations aren't spoken
    body = report[m.end():].strip() if m else report
    refs = "\n".join(f"{i + 1}. [{h['title']}]({h['url']})" for i, (h, _) in enumerate(sources))
    md = f"# {topic}\n\n*{datetime.now():%d %B %Y %H:%M}*\n\n**Summary:** {summary}\n\n{body}\n\n## Sources\n{refs}\n"
    DIR.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M}-{_slug(topic)}"
    (DIR / f"{stem}.md").write_text(md, encoding="utf-8")
    (DIR / f"{stem}.html").write_text(_to_html(topic, md), encoding="utf-8")
    (DIR / f"{stem}.json").write_text(json.dumps({"topic": topic, "summary": summary, "t": time.time(), "sources": len(sources)}),
                                      encoding="utf-8")
    _set("")
    if announce:
        import announce as ann
        ann.say(f"Your research on {topic} is ready, {config.USER_CALLSIGN}. {summary}")
    return {"summary": summary, "path": str(DIR / f"{stem}.html")}


def _safe(fn, arg):
    try:
        return fn(arg)
    except Exception as exc:
        print(f"[research] {fn.__name__} skipped: {type(exc).__name__}")
        return [] if fn is search else ""


def _to_html(title: str, md: str) -> str:
    """Small markdown -> HTML (headings, bold, lists, tables, links) for viewing in a browser."""
    out, rows = [], []

    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        return re.sub(r"\*(.+?)\*", r"<i>\1</i>", s)

    def flush():
        if rows:
            body = [r for r in rows if not re.fullmatch(r"\|?[\s:|-]+\|?", r)]
            cells = [[inline(c.strip()) for c in r.strip("|").split("|")] for r in body]
            out.append("<table>" + "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{c}</{'th' if i == 0 else 'td'}>"
                                                             for c in row) + "</tr>" for i, row in enumerate(cells)) + "</table>")
            rows.clear()
    for line in md.splitlines():
        if line.strip().startswith("|"):
            rows.append(line.strip())
            continue
        flush()
        h = re.match(r"(#{1,4})\s+(.*)", line)
        if h:
            out.append(f"<h{len(h.group(1))}>{inline(h.group(2))}</h{len(h.group(1))}>")
        elif re.match(r"\s*([-*]|\d+\.)\s+", line):
            out.append(f"<li>{inline(re.sub(r'^\s*([-*]|\d+\.)\s+', '', line))}</li>")
        elif line.strip():
            out.append(f"<p>{inline(line)}</p>")
    flush()
    return ("<!doctype html><meta charset=utf-8><title>" + html.escape(title) + "</title><style>body{font:16px/1.6 system-ui;"
            "max-width:820px;margin:40px auto;padding:0 20px;color:#222}table{border-collapse:collapse}td,th{border:1px solid #ccc;"
            "padding:6px 10px}a{color:#2563eb}</style>" + "\n".join(out))


def reports() -> list[dict]:
    out = []
    for p in sorted(DIR.glob("*.json"), reverse=True) if DIR.exists() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"id": p.stem, **d})
        except (OSError, ValueError):
            pass
    return out


def report_html(rid: str) -> str:
    p = DIR / f"{re.sub(r'[^\w.-]', '', rid)}.html"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def delete_report(rid: str) -> dict:
    rid = re.sub(r"[^\w.-]", "", rid or "")
    n = 0
    for ext in ("md", "html", "json"):
        p = DIR / f"{rid}.{ext}"
        if p.exists():
            p.unlink()
            n += 1
    return {"ok": bool(n), "message": "Deleted." if n else "Not found."}


def status() -> dict:
    try:
        d = json.loads(LIVE.read_text(encoding="utf-8"))
        if d.get("stage") and time.time() - d.get("t", 0) < 600:
            return {"running": True, "topic": d["topic"], "stage": d["stage"]}
    except (OSError, ValueError):
        pass
    return {"running": bool(_job["stage"]), "topic": _job["topic"], "stage": _job["stage"]}


# ------------------------------------------------------------------ tools
def research_topic(topic: str) -> str:
    """Research something properly in the background (many sources, a written report with citations) and tell the
    user when it's ready. Use for "research X", "look into X properly", "compare X and Y in depth", "write me a report
    on X". For a quick fact use search_web instead.

    Args:
        topic: What to research, as a clear topic or question.
    """
    if _job["stage"]:
        return f"I'm still researching {_job['topic']} ({_job['stage']}). One at a time, {config.USER_CALLSIGN}."

    def job():
        try:
            run(topic)
        except Exception as exc:
            _set("")
            import announce as ann
            ann.say(f"I couldn't finish the research on {topic}, {config.USER_CALLSIGN}: {exc}.")
    threading.Thread(target=job, daemon=True, name="research").start()
    return f"On it. I'll research {topic} in the background and tell you when the report's ready (a minute or two)."


def research_report(which: str = "latest") -> str:
    """Read out the summary of a finished research report, or list them. Use for "what did the research say",
    "read me the report on X", "what reports do I have". To show the full report, pass open_it via which="open latest".

    Args:
        which: "latest", "list", a topic word to match, or "open <topic or latest>" to open it in the browser.
    """
    items = reports()
    if not items:
        return "There are no research reports yet."
    w = (which or "latest").strip().lower()
    if w == "list":
        return "Reports: " + "; ".join(f"{r['topic']} ({datetime.fromtimestamp(r['t']):%d %b})" for r in items[:8])
    opening = w.startswith("open")
    w = w.removeprefix("open").strip() or "latest"
    r = items[0] if w == "latest" else next((x for x in items if w in x["topic"].lower()), None)
    if not r:
        return f"I couldn't find a report about '{which}'."
    if opening:
        import os
        os.startfile(str(DIR / f"{r['id']}.html"))
        return f"Opened the report on {r['topic']}."
    return f"Report on {r['topic']}: {r['summary']}"


def stop_research() -> str:
    """Stop the research that's running in the background."""
    if not _job["stage"]:
        return "No research is running."
    _job["stop"] = True
    return f"Stopping the research on {_job['topic']}."
