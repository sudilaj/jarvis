"""Read one product page (Amazon for now) without any AI: title, exact model, key specs, price, list price, stock.

Used by monitors.py for watches that have a `url`: every check fetches the page and compares with the last reading,
so a price or stock change is announced and a listing that turns into a different product is flagged.
0 Gemini requests per check.
"""
import html as _html
import re
import urllib.request

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/131.0 Safari/537.36")


def fetch(url: str, postcode: str = "") -> tuple[str, str]:
    """The page as a shopper there sees it. Amazon only shows offers for its own country's delivery locations, so with
    a postcode the session first sets "Deliver to <postcode>" (only the postcode is ever sent, never an address)."""
    import http.cookiejar
    import json as _json
    from urllib.parse import urlsplit
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(u, headers=None, data=None):
        req = urllib.request.Request(u, data=data, headers={"User-Agent": _UA, "Accept-Language": "en-AU,en;q=0.9",
                                                            **(headers or {})})
        with op.open(req, timeout=25) as r:
            return r.geturl(), r.read().decode("utf-8", "ignore")

    final, h = get(url)
    host = urlsplit(final).netloc
    if postcode and "amazon." in host:
        tok = re.search(r'id="glowValidationToken"[^>]*value="([^"]+)"', h)
        if tok:
            base = f"https://{host}"
            _u, modal = get(f"{base}/portal-migration/hz/glow/get-rendered-address-selections?deviceType=desktop"
                            "&pageType=Detail&storeContext=pc&actionSource=desktop-modal", {"anti-csrftoken-a2z": tok.group(1)})
            csrf = re.search(r'CSRF_TOKEN\s*:\s*["\']([^"\']+)["\']', modal)
            body = _json.dumps({"locationType": "LOCATION_INPUT", "zipCode": postcode, "deviceType": "web",
                                "storeContext": "generic", "pageType": "Gateway", "actionSource": "glow"}).encode()
            _u, res = get(f"{base}/portal-migration/hz/glow/address-change?actionSource=glow",
                          {"anti-csrftoken-a2z": (csrf or tok).group(1), "content-type": "application/json"}, body)
            if '"isAddressUpdated":1' not in res.replace(" ", ""):
                raise RuntimeError(f"Amazon didn't accept delivery postcode {postcode}")
            final, h = get(final)
    return final, h


def _text(s: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _element(h: str, el_id: str, size: int = 6000) -> str:
    """The HTML right after a real element with this id (not the same name inside page data/JSON)."""
    m = re.search(rf'<(?:div|span|table)[^>]*\bid="{re.escape(el_id)}"', h)
    return h[m.start():m.start() + size] if m else ""


def _price(block: str) -> float | None:
    block = re.sub(r"<script.*?</script>", "", block, flags=re.S)
    m = re.search(r'a-price-whole">([\d,]+)<.*?a-price-fraction">(\d+)<', block, re.S)
    if m:
        return float(m.group(1).replace(",", "") + "." + m.group(2))
    m = re.search(r'a-offscreen">\s*\$?\s*([\d,]+(?:\.\d{2})?)\s*<', block)
    return float(m.group(1).replace(",", "")) if m else None


def parse(url: str, h: str) -> dict:
    asin = (re.search(r"/dp/([A-Z0-9]{10})", url) or re.search(r'data-csa-c-asin="([A-Z0-9]{10})"', h))
    title = re.search(r'id="productTitle"[^>]*>(.*?)<', h, re.S)
    title = _text(title.group(1)) if title else ""
    if "captcha" in h.lower() and not title:
        raise RuntimeError("Amazon showed a robot check instead of the page")
    if not title:
        raise RuntimeError("couldn't read the product page")

    # price: only this product's own price box, never the "similar items" carousel further down
    price = list_price = None
    for box in ("corePriceDisplay_desktop_feature_div", "corePrice_desktop", "corePrice_feature_div", "apex_desktop"):
        block = _element(h, box)
        if block:
            block = block.split('id="similarities')[0]
            price = _price(re.split(r"basisPrice|a-text-price", block)[0])
            lp = re.search(r'(?:basisPrice|a-text-price).*?a-offscreen">\s*\$?\s*([\d,]+(?:\.\d{2})?)', block, re.S)
            list_price = float(lp.group(1).replace(",", "")) if lp else None
            if price:
                break

    avail = _text(_element(h, "availability", 4000))
    if re.search(r"currently unavailable|temporarily out of stock|out of stock", avail, re.I) or \
            ('id="outOfStock' in h and 'id="add-to-cart-button"' not in h):
        stock = "out of stock"
    elif re.search(r"only \d+ left", avail, re.I):
        stock = re.search(r"only \d+ left[^.]*", avail, re.I).group(0)
    elif 'id="add-to-cart-button"' in h or re.search(r"in stock", avail, re.I):
        stock = "in stock"
    else:
        stock = "unknown"
    if stock == "out of stock":
        price = None  # an out-of-stock page shows no real offer price

    specs = {}
    table = _element(h, "productOverview_feature_div", 8000)
    for row in re.findall(r"<tr.*?</tr>", table, re.S):
        cells = [_text(c) for c in re.findall(r"<td.*?</td>", row, re.S)]
        if len(cells) >= 2 and cells[0] and cells[1]:
            specs[cells[0]] = cells[1][:80]
    models = re.findall(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9]+(?:-[A-Z0-9]+)*\b", title)
    model = " / ".join(m for m in models if len(m) >= 5)
    return {"asin": asin.group(1) if asin else "", "title": title, "model": model,
            "specs": specs, "price": price, "list_price": list_price, "stock": stock}


def read(url: str, postcode: str = "") -> dict:
    final, h = fetch(url, postcode)
    return parse(final, h)


def describe(r: dict) -> str:
    money = (f"${r['price']:,.2f}" if r.get("price") else "no price shown")
    was = f" (list ${r['list_price']:,.2f})" if r.get("list_price") else ""
    return f"{r['title'][:90]}: {money}{was}, {r['stock']}."


def compare(old: dict | None, new: dict) -> list[str]:
    """What changed that the user cares about, as short sentences."""
    if not old:
        return []
    out = []
    if old.get("asin") and new.get("asin") and old["asin"] != new["asin"]:
        out.append(f"the link now goes to a different product ({new['title'][:70]})")
    elif old.get("title") and new.get("title") and old["title"] != new["title"]:
        out.append(f"the listing title changed to: {new['title'][:90]}")
    cat = lambda s: "out" if "out of stock" in (s or "") or "unavailable" in (s or "") else ("in" if s and s != "unknown" else "?")
    if cat(old.get("stock")) != cat(new.get("stock")) and "?" not in (cat(old.get("stock")), cat(new.get("stock"))):
        out.append(f"it's now {new['stock']}" + (f" at ${new['price']:,.2f}" if new.get("price") else ""))
    if old.get("price") and new.get("price") and abs(old["price"] - new["price"]) >= 0.01:
        d = new["price"] - old["price"]
        out.append(f"the price went {'down' if d < 0 else 'up'} from ${old['price']:,.2f} to ${new['price']:,.2f}")
    elif not old.get("price") and new.get("price") and old.get("stock") == new.get("stock"):
        out.append(f"it now shows a price of ${new['price']:,.2f}")
    changed_specs = [k for k in set(old.get("specs", {})) & set(new.get("specs", {})) if old["specs"][k] != new["specs"][k]]
    if changed_specs:
        out.append("the listed specs changed (" + ", ".join(f"{k}: {new['specs'][k]}" for k in changed_specs[:3]) + ")")
    return out
