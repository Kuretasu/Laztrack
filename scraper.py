"""Daily Lazada price logger. Reads products.json, writes data/prices.json,
sends a Telegram message on price drops / target reached / scrape failures.

Two ways to run it:
  * GitHub Actions (default): reads/writes the files in the checked-out repo.
  * Remote mode (e.g. from a NAS): set GH_REPO="owner/repo" and GH_TOKEN, and it
    reads products.json and saves data/prices.json straight through GitHub's API,
    so nothing needs to be cloned."""
import base64, json, os, random, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(line_buffering=True)
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Manila"))  # change to match your country
TODAY = datetime.now(TZ).strftime("%Y-%m-%d")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
SELECTORS = [  # fallbacks if structured data is missing; Lazada may change these
    ".pdp-price_type_normal", "[class*='pdp-price_color']", "[class*='pdp-price']",
]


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
    for raw in page.locator("script[type='application/ld+json']").all_text_contents():
        try:
            r = find_in_json(json.loads(raw))
            if r:
                return r
        except Exception:
            pass
    for sel in ("meta[property='product:price:amount']", "meta[property='og:price:amount']"):
        el = page.locator(sel)
        if el.count():
            r = parse_price(el.first.get_attribute("content"))
            if r:
                return r
    for sel in SELECTORS:
        el = page.locator(sel)
        if el.count():
            r = parse_price(el.first.inner_text())
            if r:
                return r
    return None


def fetch_price(browser, url, tries=3):
    for n in range(1, tries + 1):
        ctx = browser.new_context(user_agent=UA, locale="en-US", viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)
            price = extract_price(page)
            if price:
                return price
            try:
                body = page.inner_text("body")[:160].replace("\n", " ")
            except Exception:
                body = ""
            print(f"  attempt {n}: no price found. page title: {page.title()!r} | text: {body!r}")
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
    failures = 0
    failed_names = []

    # low-memory flags help on small devices like a 1 GB NAS
    launch = {"headless": True, "args": ["--disable-dev-shm-usage", "--disable-gpu"]}
    if os.getenv("PROXY_URL"):
        launch["proxy"] = {"server": os.environ["PROXY_URL"]}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        for n, p in enumerate(cfg["products"]):
            if n:
                time.sleep(random.uniform(6, 12))  # be polite, avoid hammering Lazada
            rec = db["products"].setdefault(p["id"], {"history": []})
            rec.update(name=p["name"], url=p["url"], target=p.get("target"), variant=p.get("variant"))
            print("Checking", p["name"])
            price = fetch_price(browser, p["url"])
            if price is None:
                failures += 1
                failed_names.append(p["name"])
                continue
            hist = rec["history"]
            prev = hist[-1]["price"] if hist else None
            unchanged_today = bool(hist) and hist[-1]["date"] == TODAY and hist[-1]["price"] == price
            if hist and hist[-1]["date"] == TODAY:
                prev = hist[-2]["price"] if len(hist) > 1 else None
                hist[-1]["price"] = price
            else:
                hist.append({"date": TODAY, "price": price})
            print(f"  {price} (previous {prev})")

            tg = p.get("target")
            label = p["name"] + (f" ({p['variant']})" if p.get("variant") else "")
            line = f"{label}\n{cur}{price:,.2f}"
            if unchanged_today:
                pass  # already alerted on this price today
            elif prev is not None and price < prev:
                drop = prev - price
                telegram(f"📉 Price drop! -{cur}{drop:,.2f} (-{drop / prev * 100:.1f}%)\n{line} (was {cur}{prev:,.2f})\n{p['url']}")
            elif tg is not None and price <= tg and (prev is None or prev > tg):
                telegram(f"🎯 Target reached!\n{line} (target {cur}{tg:,.2f})\n{p['url']}")
        browser.close()

    if failed_names:
        telegram("⚠️ Couldn't read the price for " + str(len(failed_names)) + " product(s):\n- "
                 + "\n- ".join(failed_names)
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
    sys.exit(1 if failures == len(cfg["products"]) and failures else 0)


if __name__ == "__main__":
    main()
