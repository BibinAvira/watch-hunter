# Phase 2 plan: releases, limited editions and community intel

Status: **Milestone 1 built** (see section 11). Sources were verified in Milestone 1; results are in `docs/SOURCES.md`.

Each milestone ends with a "What was built / dropped and why" note at the bottom of this file.

## 1. What I found in the repo

Facts that shape the design:

| Finding | Consequence |
|---|---|
| `Database.initialize_database()` runs one `executescript(SCHEMA)` of `CREATE TABLE IF NOT EXISTS`. There is no migration framework. | Add a small migration runner. The current schema becomes baseline migration 0001. All new work is additive. |
| `stock_history` gets a row only when status **or price** changes, stamped with the time the monitor *noticed* it (10-min resolution). The first row is the first time we saw the product, not when it was listed. | Analytics must collapse consecutive same-status rows, drop `UNKNOWN`, and mark windows whose start is **left-censored** (already in stock when tracking began). Durations are accurate to about ±10 min. |
| `ShopifyScraper.discover_products()` already pages `/products.json` but keeps only `url` and `name`. | Add a richer `list_catalogue()` on the same class (handle, title, `published_at`, `created_at`, tags, `body_html`, variants, prices). Rebuild `discover_products()` on top of it so Phase 1 behaviour is identical. |
| `BaseScraper._get` has a per-instance 2 s delay, no `robots.txt`, no ETag, no shared per-host limiter. | Phase 2 needs a shared `PoliteClient` (robots, per-host limiter, conditional GET). Phase 1 scrapers are left alone; I will report their robots status in `SOURCES.md`. |
| `GET /brands` **already exists** and returns `[{brand, product_count, in_stock_count, supported}]`. | Keep that shape. Add optional fields (`id`, `country`, `is_indian`, `website`). Adding fields is non-breaking. |
| Lists use `{items,total,limit,offset}`. The brief also asks for `cursor=`. | Keep the envelope and `offset`. Add an opaque `next_cursor` to the new list endpoints and accept `cursor` as an alias for the offset. Old clients are unaffected. |
| `require_api_key` lets every request through when `API_KEY` is unset. | Not acceptable for `/admin/*`. Admin uses a separate `ADMIN_API_KEY` and **fails closed** (503 if unset, 401 if wrong). A key shipped in a Flutter app must not be able to write releases. |
| `Notifier.notify(StockAlert)` and `TelegramNotifier` target one chat from env vars. | Add a generic `AlertMessage` and `Notifier.send(message, recipient)` with a default that does nothing. `notify(StockAlert)` stays as is. The message carries no Telegram-specific fields, so a future push notifier can implement it. |
| All workflows share the cache key prefix `watch-db-` and path `data/watch_hunter.db`. Concurrency group is `watch-monitor`. | A new workflow that uses the **same group name and cache prefix** shares the DB without editing `watch-monitor.yml`. |
| **The repo is public.** Workflow artifacts of public repos can be downloaded by any signed-in GitHub user. | A plain DB backup artifact would publish community posts and everything else. Backups must be encrypted (see 8). |
| Python 3.12 in CI, 3.14 locally. 70 tests pass today. | Use `zoneinfo` and add `tzdata` as a dependency. Keep new dependencies small: `feedparser`, `tzdata`. Optional extras: `praw`, `anthropic`. |

## 2. Package layout (new code only)

```
sources.json                 config for every source (id, type, brand, url, poll_interval_minutes, enabled, notes + trust, official_domains)
curated_releases.json        reviewed manual entries (Pydantic-validated)
alerts.json                  per-chat alert preferences and followed brands (defaults for the single configured chat)
intel/                       shared infrastructure
  config.py                  load + validate sources.json (Pydantic)
  http.py                    PoliteClient: robots.txt, per-host rate limit, ETag/Last-Modified, response cache, honest UA
  timeutil.py                UTC storage helpers, IST display (zoneinfo Asia/Kolkata)
  confidence.py              confirmed / reported / rumoured rules
  scheduler.py               "which sources are due?" from sources.last_polled_at + poll_interval_minutes
  run.py                     python -m intel.run [--task discovery|news|community|analytics|digest|backup|all] [--due]
discovery/                   shopify.py, html_listing.py, coming_soon.py, news_rss.py, autowatch.py
editions/                    classifier.py, extract.py, merge.py, lifecycle.py, curated.py, (llm.py in M6)
analytics/                   windows.py, stats.py, refresh.py
community/                   reddit.py, filters.py, labels.py, linking.py, digest.py, (llm.py in M6)
notifier/                    + messages.py (AlertMessage), preferences, dedupe via alerts_sent
database/migrations/         0001_baseline.sql, 0002_intel_foundation.sql, ...
database/repos/              brands, releases, editions, community, analytics, alerts (take a connection; Database class stays small)
ops/                         backup.py, restore.py, source_health.py
api/routers/                 releases, editions, calendar, stock_stats, community, admin  (+ additive change to meta.py /brands)
tests/fixtures/<source-id>/  recorded real responses + manifest.json (url, fetched_at, sha256)
tools/record_fixture.py      manual, polite recorder; never run by tests
```

## 3. Schema (additive migrations)

Timestamps are stored as ISO-8601 UTC text, the same as Phase 1. The API renders them with an offset.

Taken from your proposal unchanged: `brands`, `catalogue_snapshots`, `limited_edition_sources`, `limited_edition_status_history`, `stock_windows`, `community_post_links`.

Changes and additions, with reasons:

- **`sources`**: add `consecutive_failures`, `last_error`, `last_success_at`. These drive the "source failed N times" Telegram alert. `sources.json` is the source of truth; the table only holds runtime state.
- **`release_events`**: add `title`, `dedupe_key` (UNIQUE) so re-running a job never duplicates events. `restock`, `sold_out` and `price_change` events are **derived** from `stock_history` by the analytics job (dedupe key = product + history row id). This way the Phase 1 monitor code is not touched.
- **`limited_editions`**: add `title`, `origin` (`scraped` | `curated`), `dedupe_key`. `edition_size`, `price_inr`, `announce_date`, `sale_datetime_utc`, `sale_channel` and `region_available_in_india` are all nullable. Unknown means NULL and the API says "unknown", never a guess.
- **`limited_edition_sources`**: add `confidence_of_source` (the trust level of that one source). The edition's confidence is the best of its sources, subject to the rules in 5.2.
- **`news_items`** (new): `id, source_id, url, title, published_at, excerpt, brand_id NULL, is_release_candidate, fetched_at`. The brief needs somewhere to keep RSS output. Only title, a short excerpt and the link are stored (copyright).
- **`community_posts`**: add `author_karma`, `author_age_days` (when the platform exposes them), `fingerprint` (near-duplicate detection), `content_licence_note`.
- **`community_digests`** (new): `week, generated_at, items JSON, summary_mode`. Computed once per week, served as-is.
- **`product_stock_stats`, `brand_stock_stats`** (new): cached JSON summaries from the daily refresh, with `computed_at`.
- **`alert_preferences`** (new): `channel, recipient, alert_type, enabled, brands JSON`. **`alerts_sent`** is keyed by `(event_key, alert_type, channel, recipient)`. I added `recipient` because "never send twice" has to hold per chat.
- **`schema_migrations`** (new): version, applied_at.

Nothing in `products` or `stock_history` is altered. Brand linkage for Phase 1 products is a join on `products.brand = brands.name COLLATE NOCASE`.

## 4. Confidence rules (`intel/confidence.py`)

- `sources.json` gives each source a `trust`: `official` | `retailer` | `news` | `community`, plus `official_domains` per brand.
- `confirmed` requires at least one source whose URL host is in that brand's official domains. `reported` requires a retailer or news source. `rumoured` is community-only.
- Merging only ever **raises** confidence, and never lowers it automatically.
- A curated or admin entry states its own confidence. If it claims `confirmed` but its `source_url` is not on the brand's official domains, it is stored as `reported` and a warning is logged. This keeps "confirmed" meaningful.

## 5. Features, with reuse

### 5.1 Discovery
- Shopify stores use `ShopifyScraper.list_catalogue()` (new method on the existing class). Snapshots go to `catalogue_snapshots`. A handle not seen before becomes a `new_listing` release event. The first poll of a store is a **baseline** and emits no events, the same trick Phase 1 uses for its first HMT import (`catalogue_imported:*`).
- HTML stores (HMT style) diff the listing or new-arrivals page against the snapshot, with per-source CSS selectors in `sources.json`.
- Coming-soon detection is rule-based: tags, title, body, countdown markup and script targets. A countdown date is parsed only when it is an explicit timestamp, and is stored as UTC with the raw snippet kept as evidence.
- Auto-add to the watchlist is configured per brand in `sources.json` (`auto_watch: true`). It calls the existing `Database.add_product()`, so Phase 1 monitoring picks the product up on its next run. Auto-added products skip the Phase 1 "IN_STOCK" alert on their first check, because the new-release alert already covers it. Otherwise there would be two messages.

### 5.2 Limited editions
- Rule-based classifier and regex extraction for size, INR price and dates. Where a field is not present it stays NULL.
- Merge key is brand + normalised reference. When there is no reference it falls back to a normalised model string with a fuzzy match using stdlib `difflib`. **Two records with conflicting references never merge.** Ambiguous matches are left separate and logged.
- Lifecycle `announced → upcoming → on_sale → sold_out/ended` with a status history table. `on_sale` and `sold_out` are driven by the linked product's Phase 1 stock status when a product exists, otherwise by the source.
- Curated path: `curated_releases.json` (Pydantic, `source_url` and `confidence` required) and `POST /admin/releases`. Both go through the same importer and merge with scraped records.

### 5.3 Analytics
- Built entirely from `stock_history`. Per product: in-stock windows, time to first sell-out (flagged `start_censored` when tracking began while in stock), restock count, median gap between restocks, restock histogram by IST hour and weekday. Per brand: limited vs regular average sell-out time.
- Computed in Python on demand (needs window logic), cached in the stats tables by the daily job. The API reads the cache and falls back to computing on demand if the cache is empty.
- Small samples are reported with their `n`. The API does not return a median from fewer than 2 gaps.

### 5.5 Community
- Reddit via the official OAuth API if I can get credentials that Reddit's current terms allow. Otherwise the public `.rss` endpoints. Which one is usable is decided during verification, not assumed. Known risk: Reddit often blocks requests from cloud IP ranges, which includes GitHub Actions runners.
- Store excerpts only (about 500 chars), not full bodies, plus the permalink. Author is stored because the brief lists it. Deleted or removed posts are purged on the next ingest.
- Real-talk filter: transparent additive scoring with a `filter_reason` string, plus labels. No ML. The weights live in one file with tests for each rule.
- Linking uses a brand dictionary from `brands`/`products`, then fuzzy model/reference match. Low-confidence links are stored with their `match_confidence`, and the API only shows links above a threshold.
- Digest: cluster by linked entity and label, rank by quality score, every item is a title plus link. LLM summary is M6 only.

### 5.6 Alerts
- New alert types: `new_limited_edition`, `sale_reminder_24h`, `sale_reminder_1h`, `limited_on_sale`, `limited_sold_out`, `new_release_followed_brand`, `weekly_digest`, `source_failing`. Each has an on/off switch per `(channel, recipient)` in `alert_preferences`, seeded from `alerts.json`. The single Telegram chat from env keeps working with defaults.
- Every message shows confidence and the source link, and all times in IST.
- Reminders run as a guarded step inside the 10-minute job (see 6).
- Reminder logic: event key is `edition_id + sale_datetime_utc`, so a rescheduled sale re-reminds. The 1 h reminder is sent if `T-1h ≤ now < T` and it is not already in `alerts_sent`. The 24 h reminder is sent if `now ≥ T-24h` **and more than 1 h remains**. A stale 24 h reminder is never sent in the last hour. GitHub cron can run minutes late, so "1 hour before" means "between about 60 and 50 minutes before, or the first run after that", and the message states the actual sale time rather than "in 1 hour".

## 6. Scheduling

- **Unchanged:** `watch-monitor.yml` still runs the 10-minute stock job. One small addition in `main.py`: after the monitor finishes, a call to `intel.reminders.run()` wrapped in try/except, behind `PHASE2_REMINDERS`. It can log an error but can never change the monitor's exit code or behaviour. This is the only Phase 1 file I would edit, and I want your OK on it (see section 9).
- **New:** one orchestrating workflow, `watch-intel.yml`, cron `17,47 * * * *` (off the busy minutes). It runs `python -m intel.run --due`. The scheduler reads each source's `poll_interval_minutes` and `last_polled_at`, so discovery runs every 30-60 min, news hourly and community every 2-3 h without separate workflows. Daily and weekly tasks use fixed IST times: analytics about 03:30 IST, backup about 04:00 IST, digest Sunday about 18:30 IST. `workflow_dispatch` takes a `task` input.
- **No write races:** `watch-intel.yml` uses the same concurrency group `watch-monitor` and the same cache key prefix. Caveat to be aware of: GitHub keeps only **one pending** run per group, so if an intel run goes longer than 10 minutes, one monitor tick can be dropped. I mitigate this with a hard time budget in `intel.run` (stop at about 8 min and resume next tick) and `timeout-minutes: 12`.
- **Backup/restore** is in section 8.

## 7. API

New routers as listed in the brief. Details beyond the brief:

- `GET /brands` keeps its shape and gains optional fields.
- Every record has `confidence`, `sources[]` (url, type, fetched_at) and ISO-8601 timestamps with an offset. Calendar and sale times are returned in IST (`+05:30`), with a UTC field alongside.
- Unknown values are `null`. The Flutter app renders those as "unknown".
- OpenAPI examples on every response model, mirrored into `docs/API.md`. Version bumps from `1.0.0` to `1.1.0`.

## 8. Hardening

- **Backup:** daily `sqlite3 .backup` (a consistent snapshot, safe even with WAL), gzip, then **encrypted** with a passphrase from `BACKUP_PASSPHRASE` (secret) before `upload-artifact`, 30-day retention. Because the repo is public, an unencrypted artifact is not acceptable.
- **Restore:** `python -m ops.restore --from <file>` plus a step-by-step in the README: download the artifact, decrypt, place it at `data/watch_hunter.db`, and save a fresh cache entry via a manual `workflow_dispatch` run.
- **Source health:** `consecutive_failures` per source. A Telegram alert goes out when a source reaches N failures in a row (default 5), and one "recovered" message afterwards, deduplicated through `alerts_sent`.

## 9. Decisions I need from you

1. **Edit `main.py` to call sale reminders?** Recommended. The alternative is running reminders only from `watch-intel.yml` every 30 min, which means "1 hour before" can be late by up to 30 min. If you say no, the 10-minute job stays byte-for-byte unchanged.
2. **Backup encryption:** OK to use a `BACKUP_PASSPHRASE` GitHub secret? Without it I would skip artifact backups, since the repo is public.
3. **Reddit credentials:** do you have, or can you create, a Reddit app (client id/secret)? If not, I will try `.rss` and drop Reddit ingest if that is blocked from Actions runners.
4. **Pagination:** OK with `offset` plus an additive `next_cursor` instead of pure cursor pagination?
5. **Telegram chat scope:** keep a single configured chat for now (preferences stored per chat so more can be added later)?

## 10. Milestones and test strategy

Milestones are exactly as in the brief (1 Foundation, 2 Analytics, 3 Discovery, 4 Limited editions, 5 Community, 6 LLM, 7 Hardening). After each: all 70 existing tests plus the new ones pass, and the docs are updated.

- Parsers (Shopify catalogue, HTML listing, RSS, Reddit) are tested against **recorded real responses** in `tests/fixtures/`, saved by `tools/record_fixture.py` with a `manifest.json` of URL, fetch time and hash. I will not write fixtures by hand.
- Classifier, filter and merge rules are tested with short **synthetic input strings** inside the test files (for example, `"Limited to 500 pieces"`). These are rule unit tests, not stand-ins for source data, and they are labelled as such.
- Tests make no network calls. A guard in `conftest.py` makes any real socket connection fail the test.
- Secrets come only from environment variables.

## 11. Build notes (filled in per milestone)

### Decisions taken (you said to start; I used my recommendations)
1. Sale reminders will call a guarded hook from `main.py` (Milestone 4; not touched yet).
2. Backups will be encrypted with a `BACKUP_PASSPHRASE` secret (Milestone 7). The repo is public.
3. Reddit: robots.txt blocks `.rss`/`.json`, so only OAuth is possible. App creation failed, so Reddit ingest is disabled for now.
4. Pagination: `offset` plus an additive `next_cursor`.
5. One configured Telegram chat; preferences stored per chat.

### Milestone 1: Foundation (done)
**Built**
- Migration runner `database/migrate.py` + `database/migrations/0001_intel_foundation.sql` (tables `brands`, `sources`, `catalogue_snapshots`, `schema_migrations`). Phase 1's `SCHEMA` is untouched and is the baseline; the only Phase 1 file changed is `database/database.py` (one import and one call to `apply_migrations`).
- `sources.json` and its validated loader `intel/config.py`. A source cannot be enabled without `verified_on`; brands named by sources must exist; `official_domains` per brand will drive the `confirmed` confidence rule.
- `intel/http.py` polite client (robots.txt, per-host rate limit, ETag/Last-Modified, no evasion of 401/403/429), `intel/timeutil.py` (UTC storage, IST display).
- `database/repos/brands.py`: brand and source sync (idempotent, keeps runtime state), poll outcome recording with `consecutive_failures`.
- `tools/record_fixture.py` and 10 sets of recorded real responses in `tests/fixtures/` with SHA-256 manifests.
- A network guard in `tests/conftest.py`: any real socket connection fails a test.
- `docs/SOURCES.md`.

**Dropped or disabled, and why** (details in `docs/SOURCES.md`)
- Titan, Sonata, Fastrack, Casio, G-Shock: HTTP 403 bot blocks, not bypassed.
- Ethos, Hodinkee: terms prohibit scraping. Timex India: terms prohibit robots/data gathering (disabled, fixture removed).
- Jaipur Watch Company: disabled pending your decision (generic Shopify "no scraping" clause, same as DWC).
- Reddit: robots.txt disallows everything; OAuth credentials missing.
- Citizen, Orient, Swatch, Helios: no official Indian storefront found.

**Deviations from the plan**
- `sources` runtime columns and `brands` were created now; `news_items`, `release_events` and the rest come with the milestones that use them.
- Tests: 112 pass (70 Phase 1 + 42 new).


### Re-ordered after Milestone 1: announcements and limited editions first
You asked for announcements and limited editions before analytics, so the build order is now: news and press feeds, limited-edition detection and merge, API, alerts; then brand-store discovery, community, analytics.

**Built so far (live-tested)**
- Migration `0002_releases_and_editions.sql`: `news_items`, `limited_editions`, `limited_edition_sources`, `limited_edition_status_history`, `release_events`, `alerts_sent`.
- `editions/extract.py`: edition size, INR price and sale date from text, each with its quote; "limited warranty / limited time" are not editions.
- `editions/pipeline.py`: one record per edition sentence (price only if in the same sentence; model name only if "<Brand> <Name>" appears within the last few sentences), merge across sources, confidence only goes up, stated values are never overwritten, unknown stays NULL.
- `discovery/news.py` (RSS/Atom, Titan press pages) and `intel/run.py` (`python -m intel.run --task news`, `--show`). Poll intervals, ETag, and consecutive-failure counting are in use.
- A live run found 9 Titan limited editions (Stellar 2.0, 40 Years of Joy, Stellar 3.0 and others) and one Citizen limited edition from aBlogtoWatch.

**Known limits**
- Titan press pages have no dates, so announce date is unknown. Sale date and time are only filled when the text states them (none did).
- When a page does not name the model next to its size, the record says "Model not named in source" instead of guessing.
- The flying tourbillon's own edition size and price are not extractable (the page lists several prices); stored as unknown.
- Not yet in the API, Telegram alerts, curated file or GitHub workflow.
- Tests: 143 pass.

### Scheduled job and Telegram alert (done)
- `.github/workflows/watch-intel.yml`: every 30 min (`17,47 * * * *`), runs `python -m intel.run --task all`. Same concurrency group (`watch-monitor`) and cache key/path as the stock job, so they never write the database together. `watch-monitor.yml` is unchanged. Caveat: GitHub keeps only one pending run per group, so an overlong intel run can cost one 10-minute stock tick; timeout is 12 min.
- `notifier/messages.py` (`AlertMessage`, Indian ₹ grouping) and `Notifier.send()` (default False; Telegram implements it). The Phase 1 `notify(StockAlert)` path is unchanged.
- `editions/alerts.py`: one alert per new limited edition with confidence, unknown fields shown as "unknown", and the source link. De-duplicated in `alerts_sent`; a failed send is not recorded and is retried. The first run sends ONE summary of everything already known; a burst of more than 10 new editions is summarised. Nothing is recorded when Telegram is not configured.
- Tests: 149 pass. Not yet exercised on GitHub itself (needs a push and the Telegram secrets, which already exist for the stock job).

### Curated entries and admin endpoint (done)
- `editions/curated.py`: Pydantic-validated `CuratedEntry` (https `source_url` and `confidence` required; sale times need a UTC offset; unknown fields omitted). `confirmed` is lowered to `reported` unless the URL is on the brand's official domains. Import goes through the same create-or-merge code as scraped records (`store_candidate`): unknown fields are filled, stated values are never overwritten (conflicts are noted), confidence only rises, re-importing is idempotent.
- `curated_releases.json` ships **empty** (no invented entries). Imported by `python -m intel.run --task curated` and by `--task all` in the scheduled job. How-to: `docs/CURATED.md`.
- `POST /admin/releases` with header `X-Admin-Key`. Uses a separate `ADMIN_API_KEY` and fails closed: 503 when unset, 401 for a wrong key (the normal `X-API-Key` does not work). Phase 1 endpoints and `/health` version are unchanged.
- Refactor: the create/merge step moved out of `record_item` into `store_candidate`; existing behaviour and tests unchanged.
- Tests: 171 pass.

### Read API (done, API 1.1.0)
- New: `GET /limited-editions` (status, brand, upcoming, pagination), `GET /limited-editions/{id}` (sources, status history, `community_posts: []` for now), `GET /releases`, `GET /calendar` (India dates, `+05:30` times, timed items first), and an additive `/brands` (`?details=true`, `?all=true`). Examples in `docs/API.md`.
- `/brands` default output is byte-identical to Phase 1 (a Phase 1 test pins it). The only Phase 1 test edit: `/health` now reports version `1.1.0`.
- `/releases` is fed by limited-edition detection and by release/announcement news about tracked brands (`announced` events, de-duplicated; a story that produced limited editions does not also add a plain event).
- Pagination: offset plus an opaque `next_cursor` (alias `cursor`).
- Not built: `/stock-stats` endpoints, `/community/*`, `new_listing`/`restock`/`sold_out` events, status changes to `on_sale`/`sold_out`.
- Tests: 181 pass.

### Lifecycle, on-sale / sold-out alerts and sale reminders (done)
- **Evidence-only status changes** (`editions/lifecycle.py`): a limited edition linked to a watched product moves `announced/upcoming -> on_sale -> sold_out` from that product's stock history, with the history's own timestamps (accuracy about ±10 min). A reviewed curated/admin entry can state a status. Statuses never move backwards. A sale date passing is **not** treated as evidence, and unlinked editions are never moved by the clock (this can leave an edition at `upcoming` after its sale date; use a curated update).
- **Linking:** explicit `product_url`, or a reference found in exactly one product's URL/name of the same brand (min 5 characters). Ambiguous matches stay unlinked. Migration `0003` adds `limited_editions.product_url`.
- **Alerts:** `limited_on_sale`, `limited_sold_out` (with how long it lasted, labelled as measured by our checks), `sale_reminder_24h`, `sale_reminder_1h`; all with confidence, IST times and the source link, de-duplicated in `alerts_sent`. The reminder key includes the sale time, so a rescheduled sale reminds again. A 24 h reminder is never sent in the last hour; messages state the actual sale time because cron can run late. Transitions older than 3 days are ignored. Per-type switches via `DISABLED_ALERT_TYPES`.
- **The one Phase 1 file edit beyond migrations:** `main.py` now calls `run_phase2_hooks()` after the stock check. It imports lazily, catches every exception, can be switched off with `PHASE2_HOOKS=0`, and never changes the exit code. `watch-monitor.yml` is unchanged.
- **Found and fixed while building:** `feedparser` was missing from `requirements.txt` (it was only installed locally), which would have broken the scheduled job; added. The hook's import chain no longer pulls in the feed parser (`intel/notify.py`).
- **Deviation from the plan:** per-chat preferences are env-driven for now (`DISABLED_ALERT_TYPES`), not an `alert_preferences` table.
- New API fields: `product_id`, `lasted_seconds`; release types `sale_start` and `sold_out`.
- Tests: 201 pass.

### Selling-time analytics (done)
- `analytics/windows.py` + `analytics/stats.py`: in-stock windows from `stock_history` (UNKNOWN skipped, price-only rows collapsed), first sell-out time, restock count, median gap between restocks (null below 2 gaps), stock-up and restock histograms by IST hour and weekday, per-brand average/median sell-out for limited editions vs regular models.
- **Honesty built in:** windows already open when tracking began are `start_censored` and excluded from timing; open windows are live, never cached; every response carries a precision note (±10 min, and windows shorter than the check interval can be missed); sample sizes (`measurable_windows`) accompany every average.
- Migration `0004`: `product_stock_stats`, `brand_stock_stats` (cache with a data marker, so stale rows are never served) and `stock_windows` (derived windows). Endpoints `GET /products/{id}/stock-stats` and `GET /brands/{id}/stock-stats`.
- Refresh: `python -m intel.run --task analytics`, and `--task all` (the scheduled job) refreshes about once a day (23 h guard in `meta`). No workflow change needed.
- Checked against a copy of the local database: it works but has nothing to show (the local copy is from 9 Dec, 5 products, none ever in stock). Real numbers will appear as history accumulates in the Actions database.
- Tests: 216 pass.

### Brand-store discovery (done)
`python -m intel.run --task discovery` (also part of `--task all`, which the 30-minute `watch-intel` job runs) polls enabled `shopify` sources
(`/products.json`, DWC, Seiko India, Bangalore Watch Co) and the HMT sitemap.
* A per-source snapshot (`catalogue_snapshots`) is kept. **The first poll is a silent baseline** (no `new_listing` events). A handle that appears later is a `new_listing` release event with `confidence` (`confirmed` on the brand's own domain), the source URL, price and availability in `detail`. `occurred_at` is the store's `published_at` when it has one, else NULL.
* An incomplete or empty fetch (page error, non-JSON, empty catalogue, >20 pages) fails the poll, bumps `consecutive_failures`, and leaves the snapshot untouched, so missing products never look "new" later.
* Pre-order / coming-soon products (tag, title, or an explicit phrase in the description; refund-policy wording does not count) get a `preorder_open` / `announced` event, also on the baseline. For a NEW flagged product with no stated date, up to 3 product pages per poll are read for a countdown timer; without an explicit UTC offset only the date is kept, never a guessed time.
* Newly seen products whose text is a limited edition go through the same extraction/merge pipeline as news (size, price, sale date only from the text, exact evidence quotes).
* `auto_watch: true` on a source adds NEW products (not the baseline, max 10 per poll) to the Phase 1 watchlist, then checks each once quietly. Only brands with a Phase 1 scraper (DWC, Seiko, HMT) can be watched; for others it logs and skips. Off by default.
* Alert type `new_release`: new listings and pre-orders, last 3 days only, `FOLLOWED_BRANDS` (comma list; empty = all), skipped when a limited-edition record already uses the same URL (that has its own alert), more than 10 pending are sent as one summary, never repeated (`alerts_sent`). Disable with `DISABLED_ALERT_TYPES=new_release`.
* HMT names come from the page address only, and are labelled as such in `detail`.
* `GET /releases` items now include `detail` (null when the source gave nothing).
* Tests: `tests/test_discovery.py` (recorded real store fixtures; synthetic strings only for rule tests and labelled "Synthetic").

### Hardening: source-failure alerts and encrypted backups (done)
* **Source-down alert** (`intel/source_health.py`, alert type `source_down`): when a source fails 5 polls in a row you get one Telegram message with the last error and last success time. It is keyed on the last successful poll, so it does not repeat during one outage, and fires again only after a recovery and a new outage. Disable with `DISABLED_ALERT_TYPES=source_down`. No recovery message is sent.
* **Encrypted backup** (`tools/backup.py`): `BACKUP_PASSPHRASE=... python -m tools.backup backup` / `restore <file> [--force]`. SQLite online-backup snapshot → gzip → AES-256-GCM, key from scrypt (random salt and nonce per file). Passphrase (min 12 chars) comes from the environment only. Restore verifies the passphrase/integrity, checks it is a Watch Hunter database, refuses to overwrite without `--force`, and keeps the old file as `.bak`.
* **Workflow**: if the repo secret `BACKUP_PASSPHRASE` exists, `watch-intel` writes an encrypted backup once a day (03:xx UTC run, or any manual run) and uploads it as the artifact `watch-hunter-db-encrypted` (14 days). The repo is public, so artifacts are downloadable by any signed-in GitHub user; only the encrypted file is ever uploaded. Without the secret the step is skipped.
* Added dependency: `cryptography`. Tests: `tests/test_hardening.py`.

### Add-by-URL helper (done)
`python -m tools.add_url` (see `docs/CURATED.md`): turns text you copied from a page you opened yourself into a validated curated entry. Never fetches the URL. Ambiguous values stay unknown; evidence quotes are exact substrings. Tests: `tests/test_add_url.py` (synthetic text, labelled).

### Fixes after the first live run (done)
The first real `watch-intel` run showed two problems, both fixed:
* **Store products were mis-recorded as news.** The Seiko store gave 58 "limited editions" from 325 products, with junk names ("Seiko Watch India Pvt Ltd"), duplicates and old sold-out stock. Store products are now recorded directly: the product title is the name, the store's price is the price, the reference comes from the title, and the size is used only when the description states exactly one (several = unknown, with a note). On the baseline poll only live products (in stock or pre-order) are recorded; in-stock ones start as `on_sale`. Real Seiko result: 29 editions, real names/prices/references, no duplicates.
* **Chronograph precision read as edition size.** "1/20 second" and "1/100 second" were parsed as serial numbers "x of 20/100". They no longer are.
* **One failing Titan article no longer fails the whole poll.** The article is skipped and retried next run; only if every article fails (or the site refuses, 401/403/429, which is never worked around) does the poll fail.
* **Migration `0006_reset_store_discovery.sql`** (data repair, no schema change) deletes the editions/news rows the old logic created from the Shopify stores and clears those stores' snapshots so the next poll re-baselines with the corrected rules. News, Titan and curated editions are untouched. This is the one place a migration deletes data; it only removes rows Watch Hunter itself generated on 2026-12-22.
