"""Daily Lazada price logger.

Reads products.json (each product can have several listings of the same item),
writes data/prices.json, and sends Telegram messages on price drops, when a
target is first reached, and when prices can't be read.

Two ways to run it:
  * GitHub Actions (default): reads/writes the files in the checked-out repo.
  * Remote mode (e.g. from a NAS): set GH_REPO="owner/repo" and GH_TOKEN, and it
    reads products.json and saves data/prices.json through GitHub's API."""
import base64, json, os, random, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(line_buffering=True)
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Manila"))  # change to match your country
TODAY = datetime.now(TZ).strftime("%Y-%m-%d")
# Only send a "price drop" message when the price fell by at least this many percent
# compared with the previous check. Prices are still logged either way.
MIN_DROP_PCT = float(os.getenv("MIN_DROP_PCT", "10"))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
SELECTORS = [  # the price Lazada shows in big type; crossed-out list prices are skipped
    ".pdp-price_type_normal",
    "#module_product_price_1 [class*='pdp-price_color']:not([class*='deleted'])",
    "[class*='pdp-price_type_normal']",
    "#module_product_price_1",
    "[class*='pdp-price']:not([class*='deleted'])",
]
LIST_PRICE_SEL = "[class*='pdp-price_type_deleted']"  # the crossed-out original price
HTML_PATTERNS = [  # price data Lazada embeds in the page source
    r'"pdt_price"\s*:\s*"([^"]+)"',
    r'"salePrice"\s*:\s*\{[^{}]*?"value"\s*:\s*"?([\d.]+)',
    r'"price"\s*:\s*\{[^{}]*?"value"\s*:\s*"?([\d.]+)',
]
CUR_RE = r"(?:₱|PHP|RM|S\$|฿|₫|Rp)\s?[\d,.]+"


def parse_price(text):
    m = re.search(r"\d[\d.,\s]*", text or "")
    if not m:
        return None
    s = m.group(0).strip().replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = head.replace(",", "") + "." + tail if len(tail) == 2 else s.replace(",", "")
    elif s.count(".") > 1 or (s.count(".") == 1 and len(s.rpartition(".")[2]) == 3):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def find_in_json(node):
    if isinstance(node, dict):
        for k in ("price", "lowPrice"):
            if k in node and parse_price(str(node[k])):
                return parse_price(str(node[k]))
        for v in node.values():
            r = find_in_json(v)
            if r:
                return r
    elif isinstance(node, list):
        for v in node:
            r = find_in_json(v)
            if r:
                return r
    return None


def extract_price(page):
    """Return (price, where it came from). The visible sale price is preferred, because
    structured data on the page can hold the crossed-out list price instead."""
    for sel in SELECTORS:
        el = page.locator(sel)
        if el.count():
            r = parse_price(el.first.inner_text())
            if r:
                return r, "page: " + sel
    list_price = None
    old = page.locator(LIST_PRICE_SEL)
    if old.count():
        list_price = parse_price(old.first.inner_text())

    candidates = []
    for raw in page.locator("script[type='application/ld+json']").all_text_contents():
        try:
            r = find_in_json(json.loads(raw))
            if r:
                candidates.append((r, "ld+json"))
        except Exception:
            pass
    for sel in ("meta[property='product:price:amount']", "meta[property='og:price:amount']"):
        el = page.locator(sel)
        if el.count():
            r = parse_price(el.first.get_attribute("content"))
            if r:
                candidates.append((r, "meta tag"))
    html = page.content()
    for pat in HTML_PATTERNS:
        m = re.search(pat, html)
        if m and parse_price(m.group(1)):
            candidates.append((parse_price(m.group(1)), "page source"))
    for r, src in candidates:
        if list_price and r == list_price:
            continue  # that's the crossed-out price, not what you'd pay
        return r, src
    return None, None


def diagnose(page, n, status=None):
    """Print what the page actually contains when no price was found."""
    try:
        html = page.content()
        body = page.inner_text("body")
        samples = [s.strip() for s in re.findall(r".{0,30}" + CUR_RE, body)[:4]]
        blocks = page.locator("script[type='application/ld+json']").count()
        print(f"  attempt {n}: no price found. HTTP status: {status} | title: {page.title()[:70]!r} | page text length: {len(body)}")
        print(f"    ld+json blocks: {blocks} | pdt_price in page: {'pdt_price' in html}"
              f" | salePrice in page: {'salePrice' in html}")
        print(f"    price-like text: {samples}")
    except Exception as e:
        print(f"  attempt {n}: no price found (diagnostics failed: {e})")


def fetch_price(browser, url, tries=3):
    for n in range(1, tries + 1):
        ctx = browser.new_context(user_agent=UA, locale="en-US", viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = resp.status if resp else None
            page.wait_for_timeout(3000)
            try:
                page.wait_for_selector(", ".join(SELECTORS), timeout=8000)
            except Exception:
                pass
            page.mouse.wheel(0, 500)  # nudge lazy-loaded parts of the page
            page.wait_for_timeout(1500)
            price, src = extract_price(page)
            if price:
                old = page.locator(LIST_PRICE_SEL)
                listed = parse_price(old.first.inner_text()) if old.count() else None
                print(f"  price source: {src}" + (f" | crossed-out list price on page: {listed}" if listed else ""))
                return price
            diagnose(page, n, status)
        except Exception as e:
            print(f"  attempt {n} failed: {e}")
        finally:
            ctx.close()
        time.sleep(3)
    return None


def telegram(msg):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("[no telegram configured]", msg)
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": msg}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20)
    except Exception as e:
        print("telegram error:", e)


GH_REPO, GH_TOKEN = os.getenv("GH_REPO"), os.getenv("GH_TOKEN")
REMOTE = bool(GH_REPO and GH_TOKEN)


def gh_api(path, method="GET", body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{GH_REPO}{path}", method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def read_remote(path):
    try:
        f = gh_api("/contents/" + path)
        return json.loads(base64.b64decode(f["content"]).decode("utf-8")), f["sha"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, None
        raise


def write_remote(path, obj, sha):
    content = base64.b64encode((json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode()).decode()
    for attempt in range(2):
        body = {"message": f"Update prices {TODAY}", "content": content}
        if sha:
            body["sha"] = sha
        try:
            gh_api("/contents/" + path, "PUT", body)
            return
        except urllib.error.HTTPError as e:
            if attempt == 0 and e.code in (409, 422):
                _, sha = read_remote(path)  # file changed meanwhile; retry once
                continue
            raise


def money(cur, v):
    return f"{cur}{v:,.2f}"


def listings_of(p):
    """A product has a list of listings; older single-link products become one listing."""
    if p.get("listings"):
        return p["listings"]
    return [{"id": "main", "url": p["url"], "label": ""}]


def prev_before_today(hist):
    for e in reversed(hist):
        if e["date"] != TODAY:
            return e["price"]
    return None


def check_product(browser, p, rec, cur, state):
    """Fetch every listing of one product, update its history, send alerts."""
    ls = listings_of(p)
    tg = p.get("target")
    lrecs = rec.setdefault("listings", {})
    for k in [k for k in lrecs if k not in {l["id"] for l in ls}]:
        del lrecs[k]
    events, before, after, changed = [], [], [], False

    for j, l in enumerate(ls):
        if state["first"]:
            state["first"] = False
        else:
            time.sleep(random.uniform(6, 12))  # be polite, avoid hammering Lazada
        label = l.get("label", "")
        who = label or (f"Listing {j + 1}" if len(ls) > 1 else "")
        disp = p["name"] + (f" – {who}" if who else "")
        lr = lrecs.setdefault(l["id"], {"history": []})
        lr.update(url=l["url"], label=label)
        hist = lr.setdefault("history", [])
        print("Checking", disp)
        state["total"] += 1
        price = fetch_price(browser, l["url"])
        state["streak"] = 0 if price is not None else state["streak"] + 1
        state["ok"] += 1 if price is not None else 0
        if state["streak"] >= 4 and state["ok"] == 0:
            state["abort"] = True  # nothing has worked at all; don't hammer the rest
        prev = prev_before_today(hist)
        if prev is not None:
            before.append(prev)
        if price is None:
            state["failures"] += 1
            state["failed"].append(disp)
            if hist:
                after.append((hist[-1]["price"], who, l["url"]))
            if state["abort"]:
                break
            continue
        existing = hist[-1] if hist and hist[-1]["date"] == TODAY else None
        unchanged = existing is not None and existing["price"] == price
        if existing:
            existing["price"] = price
        else:
            hist.append({"date": TODAY, "price": price})
        after.append((price, who, l["url"]))
        print(f"  {price} (previous {prev})")
        if not unchanged:
            changed = True
            if prev is not None and price < prev and (prev - price) / prev * 100 >= MIN_DROP_PCT:
                drop = prev - price
                head = f"• {who}: " if who else "• "
                events.append(f"{head}{money(cur, price)} (was {money(cur, prev)}, "
                              f"-{money(cur, drop)} / -{drop / prev * 100:.1f}%)")

    best = min(after) if after else None  # (price, label, url)
    before_best = min(before) if before else None
    reached = (tg is not None and best is not None and best[0] <= tg and changed
               and (before_best is None or before_best > tg))
    if events or reached:
        title = "📉 Price drop!" if events else "🎯 Target reached!"
        name = p["name"] + (f" ({p['variant']})" if p.get("variant") else "")
        lines = [title, name] + events
        if len(ls) > 1 and best:
            lines.append(f"Cheapest now: {money(cur, best[0])}" + (f" ({best[1]})" if best[1] else ""))
        if reached and events:
            lines.append(f"🎯 Target reached ({money(cur, tg)})")
        elif reached:
            lines.append(f"{money(cur, best[0])} (target {money(cur, tg)})")
        lines.append(best[2] if best else ls[0]["url"])
        telegram("\n".join(lines))


def main():
    sha = None
    if REMOTE:
        cfg, _ = read_remote("products.json")
        db, sha = read_remote("data/prices.json")
        if cfg is None:
            sys.exit("Couldn't find products.json in " + GH_REPO)
        db = db or {"products": {}}
    else:
        cfg = json.load(open("products.json", encoding="utf-8"))
        try:
            db = json.load(open("data/prices.json", encoding="utf-8"))
        except Exception:
            db = {"products": {}}
    db["currency"] = cfg.get("currency", "")
    cur = db["currency"]
    state = {"first": True, "total": 0, "failures": 0, "failed": [], "streak": 0, "ok": 0, "abort": False}

    # low-memory flags help on small devices
    launch = {"headless": True, "args": ["--disable-dev-shm-usage", "--disable-gpu"]}
    if os.getenv("PROXY_URL"):
        launch["proxy"] = {"server": os.environ["PROXY_URL"]}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        for p in cfg["products"]:
            rec = db["products"].setdefault(p["id"], {})
            if "history" in rec and "listings" not in rec:  # older single-link format
                rec["listings"] = {"main": {"history": rec["history"]}}
            rec.pop("history", None)
            rec.pop("url", None)
            rec.update(name=p["name"], variant=p.get("variant"), target=p.get("target"))
            check_product(browser, p, rec, cur, state)
            if state["abort"]:
                break
        browser.close()

    if state["abort"]:
        telegram("⚠️ Lazada gave empty pages for the first " + str(len(state["failed"])) + " listings, so this run "
                 "stopped early. If you use the NAS exit node, check that the NAS is on and the "
                 "exit node is approved in Tailscale.")
    elif state["failed"]:
        telegram("⚠️ Couldn't read the price for " + str(len(state["failed"])) + " listing(s):\n- "
                 + "\n- ".join(state["failed"])
                 + "\nLazada may have changed its page or blocked the bot.")

    # drop products removed from products.json
    ids = {p["id"] for p in cfg["products"]}
    db["products"] = {k: v for k, v in db["products"].items() if k in ids}
    db["updated"] = datetime.now(TZ).isoformat(timespec="minutes")
    if REMOTE:
        write_remote("data/prices.json", db, sha)
    else:
        os.makedirs("data", exist_ok=True)
        json.dump(db, open("data/prices.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    sys.exit(1 if state["total"] and state["failures"] == state["total"] else 0)


if __name__ == "__main__":
    main()
