# Lazada daily price tracker

GitHub Actions runs `scraper.py` every day, logs prices to `data/prices.json`,
and messages you on Telegram when a price drops or hits your target.
`index.html` (GitHub Pages) draws the graphs.

## Setup (about 10 minutes)
1. Create a new GitHub repo and upload everything in this folder.
2. **Telegram bot:** message @BotFather, send `/newbot`, copy the token.
   Send any message to your new bot, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
3. Repo → Settings → Secrets and variables → Actions → add
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
   (Optional: `PROXY_URL` e.g. `http://user:pass@host:port` if Lazada blocks GitHub's IPs.)
4. Edit `products.json` with your products, currency and target prices.
5. Repo → Settings → Pages → Deploy from branch → `main` / root. Your dashboard
   appears at `https://<you>.github.io/<repo>/`.
6. Actions tab → "Check Lazada prices" → Run workflow to test it.

## Notes
- Change the run time in `.github/workflows/check-prices.yml` (cron is UTC) and
  `TZ_NAME` for your country (e.g. `Asia/Kuala_Lumpur`).
- If you get "couldn't read the price" messages, Lazada changed its page or
  blocked the runner: add a proxy, or adjust `SELECTORS` in `scraper.py`.
- Scraping may breach Lazada's terms of service. Keep it to a few products, once a day.
