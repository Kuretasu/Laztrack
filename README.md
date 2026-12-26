# Lazada price tracker

Checks your Lazada products once a day, keeps the price history, shows it on a
dashboard, and messages you on Telegram when a price drops or hits your target.

- **Daily check:** GitHub Actions runs `scraper.py` every day at 09:00 (Manila time).
- **Home connection:** the run sends its traffic out through your NAS (a Tailscale
  exit node), because Lazada blocks GitHub's own servers.
- **Dashboard:** `index.html`, hosted with GitHub Pages. Add, edit and remove
  products, see prices, and open a graph per product.
- **Alerts:** one Telegram message per product when a listing's price drops by **10% or
  more** compared with the previous check (with the amount and percentage), plus the
  cheapest price now, and when the cheapest price first reaches your target. Smaller
  drops are still logged and graphed, just not messaged. To change the 10%, edit
  `MIN_DROP_PCT` near the top of `scraper.py`.

## What's in this repo

| File | What it does |
|---|---|
| `scraper.py` | Reads each product's price, saves it, sends Telegram alerts |
| `products.json` | Your product list (the dashboard edits this for you) |
| `data/prices.json` | Price history, written by the daily run |
| `index.html` | The dashboard |
| `.github/workflows/check-prices.yml` | The daily schedule and the NAS connection |
| `requirements.txt` | Python packages for the scraper |

## Using the dashboard

Open your GitHub Pages link (`https://<your-username>.github.io/<repo-name>/`).

- **Add product:** name, optional variant label, optional target price, and one or
  more **listings** (Lazada links to the same product, for example from different
  sellers). Give each listing an optional label such as the seller's name.
  For a specific colour or size, select it on Lazada first and paste that page's link.
- **Comparing listings:** a product with several listings shows its cheapest price,
  a list of every listing's price with a **Cheapest** tag, and one line per listing
  on the graph. Your target price applies to the cheapest listing.
- **Graph icon:** shows or hides the price graph for that product.
  Above the graph, a **Daily / Weekly / Monthly** switch changes the view for all
  graphs (your choice is remembered). Weekly and monthly show one dot per week or
  month at the average price; hover or tap a dot to see the low, high and number
  of days. When there is a lot of history, the graph scrolls sideways so the dots
  stay spaced out (the price scale on the left stays put, and it opens at the newest
  data).
- **Pen icon:** edit the name, variant label, target price and listings. Add or remove
  listings with **＋ Add listing** and ✕. If you change a listing's link, you can
  choose to start a fresh price history for it.
- **Trash icon:** remove the product.
- **▼ tag:** the price is lower than the previous check.
- **Check now:** starts a price check right away.

The graph gets one point per day, so it needs a couple of days to look like a line.

### Importing old price history
Open **Settings (one-time)** on the dashboard and choose an export file (.json) from
your old tracker. The dashboard matches each product to your current listings by the
item and SKU numbers in the Lazada link (the `i123-s456` part), shows you each pair to
check, and adds the missing days to the graph. It keeps one price per day (the last
one recorded that day, Manila time), never overwrites days you already have, and is
safe to run twice. Products in the file that aren't in your tracker are skipped.
Don't import while a price check is running.

## One-time setup

### 1. GitHub
1. Create a repository and upload these files. Create the workflow file by hand
   with **Add file → Create new file**, named `.github/workflows/check-prices.yml`.
2. **Settings → Pages**: deploy from branch `main`, folder `/ (root)`.
   On a free account this needs a **public** repo, which means anyone with the link
   can see your product list and prices.

### 2. Telegram bot
1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Message your new bot (for example "hi").
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the number after
   `"chat":{"id":`. That is your chat ID.
4. Keep the token private. If it ever leaks, send `/revoke` to @BotFather.

### 3. NAS exit node (Tailscale)
1. Have Tailscale running on your NAS, and note its `100.` address on the
   **Machines** page of the Tailscale admin console.
2. On the NAS (SSH):
   ```
   echo 'net.ipv4.ip_forward = 1' | sudo tee -a /etc/sysctl.conf
   echo 'net.ipv6.conf.all.forwarding = 1' | sudo tee -a /etc/sysctl.conf
   sudo sysctl -p
   sudo tailscale set --advertise-exit-node
   ```
3. Tailscale admin console → **Machines** → your NAS → **⋯ → Edit route settings** →
   tick **Use as exit node**.
4. In **Access controls**, add a tag: `"tagOwners": { "tag:ci": ["autogroup:admin"] }`.
5. **Settings → Keys → Generate auth key**: reusable on, ephemeral on, tag `tag:ci`.
   Copy it straight away; it is only shown once.

### 4. GitHub secrets
**Settings → Secrets and variables → Actions → New repository secret**

| Secret | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Your bot token |
| `TELEGRAM_CHAT_ID` | Your chat ID |
| `TAILSCALE_AUTHKEY` | The Tailscale auth key from step 3 |
| `NAS_EXIT_NODE` | Your NAS's `100.` address |

### 5. Dashboard token (to add, edit and remove products from the dashboard)
1. GitHub profile picture → **Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → Generate new token**.
2. Repository access: only this repo. Permissions: **Contents** and **Actions**,
   both **Read and write**.
3. Open the dashboard, open **Settings (one-time)**, paste the token, and save.
   It stays in that browser only.

### 6. Test it
**Actions → Check Lazada prices → Run workflow.** It takes a few minutes. A green
check means it worked, and prices appear on the dashboard after a refresh.

## Keeping it running

- **Keep the NAS on** around the daily run time, or that day's run fails.
- **Renew the Tailscale auth key** before it expires (I believe keys last up to
  90 days): make a new one and update the `TAILSCALE_AUTHKEY` secret.
- **After a NAS reboot**, if a run fails at "Route traffic through the NAS", run
  `sudo sysctl -p` on the NAS again.
- **Don't run it over and over.** One check a day is enough; many runs in a row may
  get blocked. Each listing is one more page load, so keep it to a few per product.
- **Time zone / run time:** change `cron` and `TZ_NAME` in the workflow file.
  The cron time is in UTC.

## Troubleshooting

| Problem | What to check |
|---|---|
| Red X at "Route traffic through the NAS" | NAS is off, exit node isn't approved, or the auth key expired |
| "no price found" in the scraper log | The log prints the page title and any price-like text it found; send those lines for help |
| Dashboard says "Not checked yet" | No run has finished yet; hard refresh with Ctrl+F5 |
| Can't add products from the dashboard | Token missing or wrong permissions (Contents and Actions) |
| No Telegram messages | Check the two Telegram secrets; message your bot once first |

## Notes

- Scraping may breach Lazada's terms of service. Keep it to a few products, once a day.
- Lazada can change its pages at any time, which may require adjusting `scraper.py`.
- Never paste tokens or keys into chats, issues or commits.
