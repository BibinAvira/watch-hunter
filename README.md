# Watch Hunter

Watch Hunter watches online stores for HMT (the whole catalogue), Delhi Watch Company (DWC) and Seiko India. It records each watch's availability and price, and sends you a Telegram message when a watch comes into stock. An HTTP API (FastAPI) exposes the products and their history, for a future Flutter app.

**Status: Phase 6.**

- **Scrapers:** three brands.
- **Database:** SQLite holds the current status and full history.
- **Alerts:** Telegram messages when a watch comes into stock.
- **Automation:** GitHub Actions runs a check every 10 minutes and keeps the database between runs.
- **API:** a REST API for apps.

## Phase 2 (in progress): releases, limited editions, community intel

Plan: [docs/PHASE2_PLAN.md](docs/PHASE2_PLAN.md). Sources and what was verified or dropped: [docs/SOURCES.md](docs/SOURCES.md).

- **Milestone 1 (done):** `sources.json` (all external sources, validated by `intel/config.py`), additive database migrations (`database/migrations/`), a polite HTTP client (`intel/http.py`) and recorded test fixtures (`tests/fixtures/`, recorded with `python -m tools.record_fixture`).
- **Announcements and limited editions (working):** `python -m intel.run --task news` reads the watch news feeds and Titan's press releases and stores limited editions with source links and confidence. `python -m intel.run --show` lists them. Not in the API or Telegram yet.
- **Curated entries:** add limited editions you read in your browser (Casio, G-Shock, Instagram ...) via `curated_releases.json` or `POST /admin/releases`; see [docs/CURATED.md](docs/CURATED.md).
- **Lifecycle and reminders:** editions linked to a watched product move to on sale / sold out from its stock history; Telegram alerts for both (with how long it lasted) and 24 h / 1 h sale reminders in IST. These run right after each 10-minute stock check via a guarded hook in `main.py` (`PHASE2_HOOKS=0` turns it off).
- **Selling-time analytics:** `GET /products/{id}/stock-stats` and `GET /brands/{id}/stock-stats` (in-stock windows, sell-out time, restock patterns by IST hour/weekday; limited vs regular per brand), built from the existing stock history.
- Phase 1 behaviour is unchanged: same tables, endpoints, alerts and 10-minute job.

## Architecture

```
                    ┌──────────────┐   python main.py (GitHub Actions / cron)
watched_products ──►│   services   │──► scraper/  (HMT, DWC, Seiko)  ──► store websites
     .json          │  MonitorService ─► database/ (SQLite: products, stock_history)
                    │  alerts       │──► notifier/ (Telegram; push later)
                    └──────────────┘
                           ▲
   Flutter app ──HTTP──► api/ (FastAPI) ──► database/ (+ services for POST /products)
```

| Layer | Folder | Job | Knows nothing about |
|---|---|---|---|
| Scrapers | `scraper/` | Turn a product URL into name, status and price | Database, alerts, API |
| Storage | `database/` | Products, status changes, history queries | Websites, HTTP |
| Services | `services/` | One monitoring run: scrape, save, decide alerts. Watchlist loading | HTTP, Telegram details |
| Notifiers | `notifier/` | Deliver an alert (Telegram today) | Scraping, storage |
| API | `api/` | HTTP/JSON for apps | Scraping internals |
| CLI | `main.py` | Wires it together for one run | |

```
watch-hunter/
├── .github/workflows/
│   ├── watch-monitor.yml   # Every 10 min: run the monitor, keep the DB in the Actions cache
│   └── tests.yml           # On every push: run the test suite
├── main.py                 # CLI: one monitoring run (or --db-test)
├── config.py               # Settings from environment / .env
├── watched_products.json   # Products to monitor (added to the database on each run)
├── scraper/
│   ├── base_scraper.py     # BaseScraper: fetch_page/fetch_json, errors, ScrapedProduct
│   ├── hmt.py              # HMTScraper (HTML)
│   ├── shopify.py          # ShopifyScraper: shared by Shopify stores
│   ├── dwc.py              # DWCScraper (Shopify)
│   └── seiko.py            # SeikoScraper (Shopify store + seikowatches.com catalogue)
├── database/
│   ├── database.py         # Database: schema, products, history, filters
│   └── models.py           # StockStatus, Product, StockHistory, StockUpdate
├── services/
│   ├── monitor.py          # MonitorService: sync watchlist, check products, dispatch alerts
│   ├── alerts.py           # When a change deserves an alert
│   └── watchlist.py        # Reads watched_products.json
├── notifier/
│   ├── base.py             # Notifier interface (Telegram now, push notifications later)
│   └── telegram.py         # TelegramNotifier
├── api/
│   ├── app.py              # FastAPI app (uvicorn api.app:app)
│   ├── schemas.py          # JSON contract for clients
│   ├── dependencies.py     # Settings, per-request DB, API key
│   └── routers/            # products, history, brands/health
├── tests/                  # pytest suite (no network)
└── docs/API.md             # API reference for app developers
```

## Requirements

- Python 3.12 or newer
- A Telegram account (for alerts)

## Installation

```bash
git clone <your-repo-url> watch-hunter   # or copy the folder
cd watch-hunter
python3 -m venv .venv
source .venv/bin/activate                # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt          # add -r requirements-dev.txt to run the tests
```

Run `deactivate` to leave the virtual environment.

## Creating a Telegram bot with BotFather

1. In Telegram, open a chat with **@BotFather** (the official account has a blue checkmark).
2. Send `/newbot`.
3. Choose a display name, e.g. `Watch Hunter`.
4. Choose a username that ends in `bot`, e.g. `my_watch_hunter_bot`.
5. BotFather replies with a **bot token** like `123456789:ABCdef...`. Keep it secret, because anyone who has it can control your bot.

### Getting your chat ID

1. Open a chat with your new bot and send it any message, e.g. `hi`. A bot can't message you until you've messaged it first.
2. In a browser, open (replace `<TOKEN>`):
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
3. In the JSON, find `"chat":{"id":123456789,...}`. That number is your chat ID.
   Group chat IDs are negative, e.g. `-1001234567890`.

If `getUpdates` returns an empty `result`, send the bot another message and refresh the page.

## Environment configuration

For local runs, copy the template and fill it in:

```bash
cp .env.example .env
```

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | empty | Token from BotFather. Without it (or the chat ID), alerts are only written to the log |
| `TELEGRAM_CHAT_ID` | empty | Chat that receives alerts |
| `DATABASE_PATH` | `watch_hunter.db` | SQLite file |
| `WATCHED_PRODUCTS_PATH` | `watched_products.json` | Watchlist file |
| `REQUEST_TIMEOUT` | `10` | HTTP timeout in seconds |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `API_KEY` | empty | If set, `POST /products` needs the header `X-API-Key: <value>` |
| `API_CORS_ORIGINS` | empty | Comma-separated browser origins allowed to call the API (e.g. a Flutter web build) |

`.env` is in `.gitignore`. Real environment variables take precedence over `.env`. In production (GitHub Actions or a server), set environment variables instead and don't create a `.env` file.

## Watched products

`watched_products.json` says what to monitor. Products can also be added through the API (`POST /products`). It has two kinds of entry:

```json
[
  { "brand": "HMT", "all": true,
    "include": ["kohinoor", "sangam", "tareeq", "himalaya", "janata", "pilot", "stellar dass", "jawan"] },
  { "brand": "DWC",   "name": "Terra",
    "url": "https://delhiwatchcompany.com/products/dwc-terra" },
  { "brand": "Seiko", "name": "5 Sports SKX Redux SRPL83", "category": "Automatic",
    "url": "https://seikowatches.co.in/products/5-sports-skx-redux-in-koniro-blue-srpl83k1" }
]
```

**A whole brand** (`"all": true`): on every run, the brand's full catalogue is read and any product not yet in the database is added. For HMT that's the site's own `sitemap.xml` (about 126 watches); for DWC and Seiko it's the store's product list. New models are picked up automatically.

- **First import:** every watch's current status is recorded **without alerts**, so you don't get a message for each watch that happens to be in stock.
- **After that:** you get **Back in stock** when a watch restocks, and **In stock** when a newly listed model appears already available.
- **Optional `"include": [...]`:** keeps only products whose name or URL contains at least one of these phrases. Matching ignores case and treats `-` as a space, so `"stellar dass"` matches the DASS series but not DASL. Families not on sale yet (e.g. Himalaya) are picked up as soon as HMT lists them.
- **Optional `"exclude": [...]`:** skips products containing any of these phrases, e.g. `["strap", "bracelet"]` for stores that also sell accessories.
- **Names:** HMT names are first guessed from the URL, then replaced by the real name from the product page on the first check.

**One product** (`name` + `url`): `name` is your own label and `category` is optional. `brand` must be a supported brand, and the URL must be a product page on that brand's site:

| Brand | Website | Product URL looks like |
|---|---|---|
| `HMT` | hmtwatches.in | `https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey` |
| `DWC` | delhiwatchcompany.com | `https://delhiwatchcompany.com/products/dwc-terra` (add `?variant=<id>` to watch one colour) |
| `Seiko` | seikowatches.co.in (store) or seikowatches.com/in-en (catalogue) | `https://seikowatches.co.in/products/…` or `https://www.seikowatches.com/in-en/products/5sports/srpl83` |

Removing an entry from the JSON doesn't delete the product from the database. It is still checked on each run.

## Running a check

```bash
python main.py
```

```
HMT | Kohinoor Quartz B1 Grey
  Status : OUT_OF_STOCK
  Price  : ₹2,899
  URL    : https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey
  Source : product_page
```

Each run adds any new products from the watchlist, then checks every product in the database. For each one it saves the status and price and records changes in the history.

**When an alert is sent:**

- **Back in stock:** the watch was `OUT_OF_STOCK` and is now `IN_STOCK`.
- **In stock:** the watch was found `IN_STOCK` on its first successful check.

Nothing is sent while a watch stays in stock, and nothing is sent when it goes out of stock. If a page can't be read clearly (`UNKNOWN`), the last known status is kept, so a flaky page can't cause repeat alerts.

The exit code is `1` only if no product could be checked at all, or if the configuration is invalid. If just some products fail, the run still exits `0`, so one flaky page doesn't mark a scheduled run as failed.

### How each scraper works

- **HMT** reads the product page's `._product-detail-content` block. "Out Of Stock" or a **Notify Me** button means out of stock; **Add To Cart** means in stock. Sometimes the site sends a JavaScript check page instead. The scraper doesn't try to get past it: it uses the product's card on the homepage instead (`Source : listing`).
- **DWC** and **Seiko India's store** run on Shopify. Every Shopify product has a public JSON version at `/products/<handle>.js`, with an `available` flag and prices. That's far more reliable than reading the page's HTML (`Source : shopify_json`).
- **Seiko catalogue** (`seikowatches.com/in-en/...`) pages only show a price. If the page has a **Shop Online** link, the scraper checks that store product instead. Without one, the watch isn't sold online and is reported as `OUT_OF_STOCK`.
- Requests to the same site are spaced 1 second apart for HMT and 2 seconds for the others. A full HMT check (~130 pages) takes about 2.5 minutes.
- Errors are reported per product: timeouts, connection problems, HTTP errors, 404s, rate limiting, empty or invalid pages.

**Adding a brand:** subclass `BaseScraper` (or `ShopifyScraper` if the store runs on Shopify; then you only set `brand` and `domains`), and add the class to `SCRAPER_CLASSES` in `scraper/__init__.py`. The monitor, the API and the brand list pick it up automatically.

### Troubleshooting

| Log message | Fix |
|---|---|
| `TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set` | Alerts are only logged. Set both variables (or GitHub secrets) |
| `Telegram API error (HTTP 401 ...)` | The bot token is wrong |
| `Telegram API error (HTTP 400 ... chat not found)` | Wrong chat ID, or you haven't messaged the bot yet |
| `Skipping watchlist entry ...: Not a DWC product URL` | The URL doesn't match the brand, or isn't a product page |
| `Timed out after 10s` / `Website error (HTTP 5xx)` | The site is slow or down; it's retried on the next run |
| `Rate limited by the website (HTTP 429)` | Too many requests; check less often |
| `... isn't listed on: https://hmtwatches.in/` | The HMT product page sent a bot check and the product isn't on the homepage; it's retried on the next run |

### Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
python main.py --db-test      # quick database self-check, no setup needed
```

The tests use small HTML/JSON samples modelled on the real sites, plus fake scrapers, so they never contact the stores or Telegram. GitHub runs them on every push (`.github/workflows/tests.yml`).

## API

```bash
uvicorn api.app:app --reload           # local development
# open http://127.0.0.1:8000/docs      # interactive docs; schema at /openapi.json
```

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/products` | List products. Filters: `brand`, `status`, `q` (search); pagination: `limit`, `offset` |
| `GET` | `/products/{id}` | One product plus `price_history` and `availability_history` (chart-ready) |
| `GET` | `/products/{id}/history` | That product's raw history entries |
| `GET` | `/history` | History across products: `product_id`, `brand`, `since`, `limit`, `offset` |
| `POST` | `/products` | Start watching a URL (brand is inferred). `?check=true` checks it immediately |
| `GET` | `/brands` | Supported brands with product and in-stock counts |
| `GET` | `/health` | Liveness check |

Full reference with JSON examples, and how each planned Flutter feature maps to the API: [docs/API.md](docs/API.md).

The API reads the same SQLite database that `python main.py` writes. Running both on the same machine shares the data, and SQLite's WAL mode lets the API read while a check is writing.

## Automatic monitoring with GitHub Actions

`.github/workflows/watch-monitor.yml` runs `python main.py` on GitHub's servers every 10 minutes. Your computer doesn't need to be on.

### 1. Push the project to GitHub

1. Create an empty repository on GitHub (**+** → **New repository**). Don't add a README, `.gitignore` or licence, because the project already has them. See [Cost and limits](#cost-and-limits) before choosing public or private.
2. In the project folder:

   ```bash
   git init -b main
   git add .
   git status        # check: no .env, .venv/, logs/, data/ or *.db in the list
   git commit -m "Watch Hunter"
   git remote add origin https://github.com/<your-username>/watch-hunter.git
   git push -u origin main
   ```

   `.gitignore` already excludes `.env`, `.venv/`, logs and database files. Check `git status` anyway before the first commit: **`.env` must never be pushed**, because it holds your bot token.

With the [GitHub CLI](https://cli.github.com/), `gh repo create watch-hunter --private --source . --push` creates the repository and pushes in one step. Use `--public` instead for a public repository.

### 2. Add the secrets

The workflow gets your Telegram details from GitHub Secrets. There is no `.env` on GitHub.

1. Open the repository on GitHub → **Settings** → **Secrets and variables** → **Actions**.
2. Click **New repository secret** and add:

   | Name                 | Value                                   |
   |----------------------|-----------------------------------------|
   | `TELEGRAM_BOT_TOKEN` | The token from BotFather                |
   | `TELEGRAM_CHAT_ID`   | Your chat ID (see "Getting your chat ID") |

   Names are case-sensitive and must match exactly. Paste only the value: no quotes and no `NAME=` prefix.

Or with the GitHub CLI (it prompts for each value, so nothing lands in your shell history):

```bash
gh secret set TELEGRAM_BOT_TOKEN
gh secret set TELEGRAM_CHAT_ID
```

Once saved, a secret's value can't be viewed again. To change it, add it again with the same name. GitHub hides secret values in run logs (shown as `***`), and workflows triggered by pull requests from forks don't receive them.

### 3. Start it

Scheduled runs start on their own once the workflow file is on the default branch. To test straight away, open the **Actions** tab → **Watch Monitor** → **Run workflow**.

### How automatic monitoring works

Each run is a fresh, empty Linux machine that:

1. **Checks out the repository**, including `watched_products.json`.
2. **Sets up Python 3.12** and **installs `requirements.txt`**, reusing cached pip downloads.
3. **Restores the database** (`data/watch_hunter.db`) saved by the previous run, from the GitHub Actions cache. This is how it knows the last status of each watch.
4. **Runs `python main.py`** with the secrets as environment variables. It adds new watchlist entries, checks every product, saves the results and sends Telegram alerts. No input or `.env` is needed.
5. **Saves the database** back to the cache for the next run, even if the run failed.

Things to know:

- **Timing is approximate.** GitHub schedules use UTC and often start runs a few minutes late when its servers are busy. Occasionally a run is skipped.
- **Only one run at a time,** so two runs can't overwrite each other's database. A run takes about 1–3 minutes, depending on how many HMT watches are included, and is stopped after 15.
- **Losing the saved database** (GitHub deletes caches unused for 7 days, or you delete it under **Actions** → **Caches**) means starting from scratch. The next run re-adds the watchlist, and any watch that's currently in stock triggers one "In stock" alert.
- **The cached database belongs to GitHub Actions.** A local `python main.py` or a local API uses its own database file. To serve the API with the same data, run the monitor and the API on one server (see below).
- **Failed runs** (exit code 1) show a red ✗ in the Actions tab, and GitHub emails you by default. Output is under **Actions** → a run → **monitor** → **Run Watch Hunter**.
- **To change what's monitored,** edit `watched_products.json`, commit and push.
- **To pause monitoring,** go to **Actions** → **Watch Monitor** → **⋯** → **Disable workflow**.

### Cost and limits

These were GitHub's rules at the time of writing; check [GitHub's Actions billing page](https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions) for current numbers.

- **Public repository:** Actions minutes are free. Only the code and `watched_products.json` are public; secrets and the cached database are not.
- **Private repository:** usage counts against your monthly allowance (2,000 minutes on the Free plan). Each run is billed in whole minutes. With the current watchlist (about 60 watches), a run takes about 2 billable minutes. That's roughly **8,600 minutes a month** at every 10 minutes, **2,900** at every 30 minutes and **1,440** at every hour. Only hourly fits the free plan. On the free plan, make the repository public, or run the monitor on your own computer or a server instead (see below).
- In **public** repositories, GitHub turns off scheduled workflows after 60 days without commits. If that happens, re-enable the workflow from the Actions tab.
- Runs come from GitHub's data-centre IP addresses. If hmtwatches.in sends those its bot check page, the HMT scraper uses the homepage listing instead.

## Running the monitor and API on a server

A Flutter app needs the API reachable on the internet, reading the same database the monitor writes. The simplest setup is one small Linux server (any VPS):

```bash
# API (behind a reverse proxy such as Caddy or nginx for HTTPS)
API_KEY=<long-random-string> uvicorn api.app:app --host 127.0.0.1 --port 8000

# Monitor every 10 minutes (crontab -e)
*/10 * * * * cd /srv/watch-hunter && .venv/bin/python main.py >> logs/cron.log 2>&1
```

Set `DATABASE_PATH` to the same file for both. With this setup, disable the GitHub Actions monitor so you don't get alerts from two places. Before the API is used by more than one person, it needs user accounts (see docs/API.md).

## Roadmap

- **Phase 1:** foundation and Telegram notifications ✅
- **Phase 2:** SQLite database and stock-change tracking ✅
- **Phase 3:** HMT scraper ✅
- **Phase 4:** save results, Telegram stock alerts (built as part of Phase 6) ✅
- **Phase 5:** automatic runs on GitHub Actions ✅
- **Phase 6:** DWC and Seiko scrapers, FastAPI layer, service layer, tests ✅
- **Next:** Flutter app: user accounts, per-user wishlists, push notifications (see docs/API.md)

### Backups
Set a GitHub secret `BACKUP_PASSPHRASE` (12+ characters; keep a copy somewhere safe, a lost passphrase cannot be recovered) to get a daily encrypted database backup as a workflow artifact. Restore with `BACKUP_PASSPHRASE=... python -m tools.backup restore watch-hunter.db.enc --db data/watch_hunter.db --force`. See `docs/PHASE2_PLAN.md`.
