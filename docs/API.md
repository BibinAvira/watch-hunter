# Watch Hunter API

Reference for building a client, such as the planned Flutter app. The live, always-current schema is served by the API itself:

- Interactive docs: `GET /docs`
- OpenAPI 3 JSON: `GET /openapi.json`. You can generate a typed Dart client from it, e.g. with `openapi-generator generate -g dart-dio -i http://<host>/openapi.json`.

Version: `1.1.0` (also returned by `/health`). 1.1.0 only adds endpoints and optional fields; every 1.0.0 endpoint and response is unchanged.

## Conventions

- **JSON** request and response bodies, UTF-8.
- **Timestamps** are ISO-8601 in UTC, e.g. `"2026-12-09T06:35:27Z"`.
- **Status** is one of `IN_STOCK`, `OUT_OF_STOCK`, `UNKNOWN`. `UNKNOWN` means the watch hasn't been checked successfully yet.
- **Prices** are numbers in `currency` (always `"INR"` today). `price` is `null` when unknown.
- **Lists are paginated:**
  ```json
  { "items": [ ... ], "total": 42, "limit": 50, "offset": 0 }
  ```
  To fetch the next page, request `offset = offset + limit` while `offset + limit < total`. The largest `limit` is 500.
- **Errors** use FastAPI's format: `{"detail": "Product 99 not found"}`. Validation errors (`422`) give `detail` as a list of field problems.
- **Confidence** (Phase 2 records): `confirmed` = the brand's own site or announcement, `reported` = a credible retailer or news site, `rumoured` = community only. Every Phase 2 record also has `sources[]` (`url`, `type`, `fetched_at`, `evidence_quote`).
- **Unknown is `null`.** Dates, prices, edition sizes and sale times are never guessed: show `null` as "unknown".
- **Times:** stored in UTC and returned as ISO-8601. Sale times also come as `*_ist` with the `+05:30` offset for display.
- **Cursor pagination (Phase 2 lists):** same `{items,total,limit,offset}` plus `next_cursor`. Pass it back as `cursor`, or keep using `offset`. `next_cursor` is `null` on the last page.
- **Authentication:** reads are open. If the server sets `API_KEY`, `POST` requests need the header `X-API-Key: <key>`, otherwise they get `401`.

## Endpoints

### `GET /products`

| Query | Example | Meaning |
|---|---|---|
| `brand` | `HMT` | Exact brand, case-insensitive |
| `status` | `IN_STOCK` | Only products with this current status |
| `q` | `pilot` | Search in name and brand (substring, case-insensitive) |
| `limit`, `offset` | `20`, `40` | Pagination (default 50, 0) |

```json
{
  "items": [
    {
      "id": 1, "brand": "HMT", "name": "Kohinoor Quartz B1 Grey",
      "url": "https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey",
      "category": null, "status": "OUT_OF_STOCK", "previous_status": "OUT_OF_STOCK",
      "in_stock": false, "price": 2899.0, "currency": "INR",
      "last_checked": "2026-12-09T06:35:28Z", "created_at": "2026-12-09T06:35:21Z"
    }
  ],
  "total": 3, "limit": 50, "offset": 0
}
```

- `last_checked` is the last successful check.
- `previous_status` is the status before that check.

### `GET /products/{id}`

Returns the same fields as the list, plus two chart-ready series, oldest first:

```json
{
  "id": 4, "brand": "DWC", "name": "Terra", "status": "OUT_OF_STOCK", "price": 4499.0, "...": "...",
  "price_history":        [ { "price": 4499.0, "at": "2026-12-09T06:35:27Z" } ],
  "availability_history": [ { "status": "UNKNOWN",      "at": "2026-12-09T06:35:21Z" },
                            { "status": "OUT_OF_STOCK", "at": "2026-12-09T06:35:27Z" } ]
}
```

- `price_history` has one point per price change.
- `availability_history` has one point per status change.
- Values hold until the next point. Draw both as step charts, and extend the last point to "now".
- `404` if the product doesn't exist.

### `GET /products/{id}/history`

The product's raw history entries, newest first, paginated. Each entry looks like `{id, product_id, status, price, checked_at}`.

### `GET /history`

History across all products, newest first, paginated.

| Query | Meaning |
|---|---|
| `product_id` | One product |
| `brand` | Only products of this brand |
| `since` | ISO-8601 time; entries at or after it (no time zone = UTC) |

A history entry is written when a product is added and whenever its status or price changes, not on every check. Use `since` to fetch only what's new since the app's last sync.

### `POST /products`

Start watching a product.

```json
{ "url": "https://delhiwatchcompany.com/products/dwc-terra", "name": "Terra",
  "brand": "DWC", "category": "Automatic" }
```

- `brand` is optional: it's worked out from the URL's website.
- `?check=true` checks the product right away (a few seconds), so the response already has its status and price. Otherwise they stay `UNKNOWN`/`null` until the next monitoring run.
- `201` with the new product.
- `200` with the existing product if the URL is already watched (safe to retry).
- `400` if the brand or URL isn't supported, e.g. not a product page.
- `401` if the API key is missing or wrong (when the server sets `API_KEY`).
- `422` if a field is invalid.

### `GET /brands`

```json
[ { "brand": "DWC",   "product_count": 1, "in_stock_count": 0, "supported": true },
  { "brand": "HMT",   "product_count": 3, "in_stock_count": 0, "supported": true },
  { "brand": "Seiko", "product_count": 1, "in_stock_count": 0, "supported": true } ]
```

Every supported brand is listed, even with no products yet, so the app can offer it as a filter or when adding a watch.

### `GET /health`

`{"status": "ok", "version": "1.0.0", "products": 5}`

## Releases and limited editions (API 1.1.0)

### `GET /limited-editions`

| Query | Meaning |
|---|---|
| `status` | `announced`, `upcoming`, `on_sale`, `sold_out`, `ended` |
| `brand` | Brand name, case-insensitive (`Titan`) |
| `upcoming=true` | Known future sale date (or status `upcoming`), not sold out, soonest first |
| `limit`, `offset`, `cursor` | Pagination (limit max 200) |

```json
{
  "items": [{
    "id": 7, "brand": "Titan", "title": "Titan Astra Meteorite Automatic", "model": "Titan Astra Meteorite Automatic",
    "reference": null, "edition_size": 300, "price_inr": 129995.0, "currency": "INR", "announce_date": null,
    "sale_date": null, "sale_datetime_utc": null, "sale_datetime_ist": null, "sale_channel": null,
    "region_available_in_india": true, "status": "announced", "confidence": "confirmed", "origin": "scraped",
    "notes": null, "created_at": "2026-12-22T07:11:02Z", "updated_at": "2026-12-22T07:11:02Z",
    "sources": [{"url": "https://www.titancompany.in/news/titan-launches-stellar-20-cosmic-inspired-watch-collection",
                 "type": "official", "fetched_at": "2026-12-22T07:11:02Z",
                 "evidence_quote": "This variant is limited to 300 pieces and is priced at INR 1,29,995."}]
  }],
  "total": 9, "limit": 50, "offset": 0, "next_cursor": null
}
```

- `sale_channel`: `brand_site`, `boutique`, `retailer`, `raffle`, `pre_order`, `other` (or `null`).
- `sale_date` is an India date; `sale_datetime_utc`/`sale_datetime_ist` are set only when a time is stated.
- `origin` is `scraped` or `curated` (added by hand).
- `product_id` is the watched Phase 1 product linked to this edition (or `null`). When linked, its stock history moves the status: first in-stock = `on_sale`, then out of stock = `sold_out`. Statuses never move backwards, and a passed sale date alone changes nothing.
- `notes` can say "Edition size not stated in this source" or record a conflict between sources.

### `GET /limited-editions/{id}`
Same fields plus `status_history` (`old_status`, `new_status`, `changed_at`), `lasted_seconds` (time between `on_sale` and `sold_out` as seen by our checks, about ±10 min; `null` if unknown) and `community_posts` (always `[]` until community ingest exists). `404` if missing.

### `GET /releases`
Announcements and new listings, newest first. Query: `brand`, `type` (`new_listing`, `announced`, `preorder_open`, `sale_start`, `restock`, `sold_out`, `price_change`), `since` (ISO-8601, no zone = UTC), `limit`, `offset`, `cursor`.

```json
{ "id": 3, "brand": "Titan", "type": "announced", "title": "Titan Launches Stellar 2.0 – A Cosmic-Inspired Watch Collection",
  "occurred_at": null, "detected_at": "2026-12-22T07:11:02Z", "confidence": "confirmed",
  "sources": [{ "url": "https://www.titancompany.in/news/titan-launches-stellar-20-cosmic-inspired-watch-collection",
                "type": "official", "fetched_at": "2026-12-22T07:11:02Z", "evidence_quote": null }] }
```
`occurred_at` is `null` when the source gives no date (Titan's press pages show none); `detected_at` is when Watch Hunter first saw it. Types now produced: `announced`, `sale_start` (went on sale) and `sold_out`.


`detail` (added in 1.1.0, nullable): facts the source gave, such as `price ₹…; in stock`, `Pre-order (tag 'pre-order'); launch date not stated`. Types now include `new_listing`, `preorder_open` and `announced` from store discovery.

### `GET /calendar?from=&to=`
Upcoming sale dates for a calendar view. `from`/`to` are India dates (default: today to +90 days; max range 366 days; `400` if `to` is before `from`).

```json
{ "from": "2027-01-01", "to": "2027-01-31", "timezone": "Asia/Kolkata",
  "items": [{ "limited_edition_id": 12, "title": "…", "brand": "Casio", "date_ist": "2027-01-05",
              "sale_datetime_ist": "2027-01-05T18:30:00+05:30", "sale_datetime_utc": "2027-01-05T13:00:00Z",
              "time_known": true, "status": "upcoming", "confidence": "confirmed", "sale_channel": "boutique",
              "sources": [ … ] }] }
```
Same day: items with a known time come first. When only a date is known, `time_known` is `false` and `sale_datetime_*` are `null`. Sold-out and ended editions are left out.

### `GET /brands` (extended, backwards compatible)
Default response is exactly as before. `?details=true` adds `id`, `country`, `is_indian`, `website` to each brand. `?all=true` also lists brands known only from releases (Titan, Casio, G-Shock ...) and implies `details`.

### `POST /admin/releases`
Add a reviewed limited edition. Requires header `X-Admin-Key` (the server's `ADMIN_API_KEY`, separate from `API_KEY`). `503` if the server has no `ADMIN_API_KEY` (admin is off), `401` wrong key, `400` unknown brand, `422` invalid. `201` created, `200` merged into an existing record. Body and rules: [CURATED.md](CURATED.md). Optional `status` (`on_sale`, `sold_out`, `ended` ... only when the source says so; moves forward only) and `product_url` (a watched product page, to link stock history).

```json
{ "brand": "Casio", "title": "…", "edition_size": 5000, "price_inr": 12995, "sale_channel": "boutique",
  "source_url": "https://www.casio.com/in/watches/gshock/products/collection/special/", "confidence": "confirmed" }
```
Response: `{"id": 12, "created": true, "confidence": "confirmed", "note": null}`. A `confirmed` entry whose `source_url` is not on the brand's own domains comes back as `reported` with a `note`.

*Not built yet:* `/community/*`.

## Selling-time statistics (API 1.1.0)

Built from the stock history Watch Hunter already records. **Accuracy:** history rows are written when a status changes, stamped when the 10-minute check noticed it, so every time is good to about ±10 minutes, and an in-stock window shorter than that can be missed entirely (a watch that sells out in minutes may look as if it was never in stock). Every response carries this as `precision_note`.

### `GET /products/{id}/stock-stats`
```json
{
  "product_id": 4, "brand": "DWC", "name": "Terra", "current_status": "OUT_OF_STOCK",
  "computed_at": "2026-12-22T09:00:00Z", "tracked_since": "2026-12-09T06:35:21Z",
  "windows": [{ "in_stock_from": "2026-12-10T05:03:11Z", "in_stock_until": "2026-12-10T05:23:09Z",
                "duration_seconds": 1198, "start_censored": false, "ongoing": false }],
  "summary": { "in_stock_windows": 1, "closed_windows": 1, "restocks": 0,
               "first_sellout": { "seconds": 1198, "start_censored": false, "sold_out": true },
               "measurable_windows": 1, "median_in_stock_seconds": 1198.0, "mean_in_stock_seconds": 1198.0,
               "restock_gaps": 0, "median_seconds_between_restocks": null },
  "stock_up_patterns": { "timezone": "Asia/Kolkata", "events": 1, "by_hour_ist": [0,0,0,0,0,0,0,0,0,0,1,0,0,0,0,0,0,0,0,0,0,0,0,0],
                         "by_weekday_ist": [0,0,0,1,0,0,0], "weekday_labels": ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"] },
  "restock_patterns": { "...": "same shape; second and later windows only" },
  "precision_note": "Times come from stock checks about every 10 minutes ..."
}
```
- `windows`: every time the product was in stock. `ongoing: true` means it is in stock now (`in_stock_until` is `null`; `duration_seconds` is the time so far).
- `start_censored: true`: the product was already in stock when tracking began, so the real start is unknown. Such windows are **left out** of `first_sellout.seconds`, the median and the mean, which use only windows with both ends observed (`measurable_windows` is the sample size).
- `restocks`: in-stock windows after the first one. `median_seconds_between_restocks` is `null` until there are at least 2 gaps.
- `stock_up_patterns`: when stock appears (every window whose start was observed); `restock_patterns`: the second and later windows only. `by_hour_ist` has 24 counts, `by_weekday_ist` 7 counts, Monday first.
- `404` if the product does not exist. Nothing is invented: a product with no in-stock history returns empty windows and `null` statistics.

### `GET /brands/{id}/stock-stats`
Brand ids come from `GET /brands?details=true`.
```json
{ "brand_id": 2, "brand": "DWC", "computed_at": "2026-12-22T09:00:00Z",
  "limited_editions": { "products": 1, "products_with_stock_windows": 1, "in_stock_windows": 1, "measurable_windows": 1,
                        "average_sellout_seconds": 1800.0, "median_sellout_seconds": 1800.0 },
  "regular_models":   { "products": 3, "products_with_stock_windows": 2, "in_stock_windows": 4, "measurable_windows": 3,
                        "average_sellout_seconds": 36000.0, "median_sellout_seconds": 28800.0 },
  "stock_up_patterns": { "...": "as above, across the brand" }, "precision_note": "..." }
```
`limited_editions` covers the brand's products that are linked to a limited edition; `regular_models` is the rest. Averages are `null` when there is no measurable sample, so always read `measurable_windows` next to them.

Statistics are cached in `product_stock_stats` / `brand_stock_stats` and refreshed daily by the scheduled job; a cached row is only served while the underlying history is unchanged, otherwise it is recomputed on request.

## Flutter features → API

| Feature | Available now | Still to build |
|---|---|---|
| **Search** | `GET /products?q=…` | |
| **Brand filters** | `GET /brands` for the chips; `GET /products?brand=…` | |
| **Stock dashboard** | `GET /brands` (counts per brand), `GET /products?status=IN_STOCK`, `GET /history?since=…` for "recent changes" | |
| **Price charts** | `GET /products/{id}` → `price_history` / `availability_history` | |
| **Watch wishlist** | `POST /products` adds a watch for everyone using this server | User accounts and a per-user wishlist (`/me/wishlist`), so each person has their own list |
| **Push notifications** | Alerts already go through the `Notifier` interface (`notifier/base.py`); Telegram is one implementation | A push notifier (e.g. Firebase Cloud Messaging) that implements `Notifier`, plus device-token registration (`POST /devices`) and per-user alert routing |

### Planned additions (not implemented)

These fit the current design without breaking existing clients:

- **Accounts:** tables `users`, `wishlist (user_id, product_id)`, `devices (user_id, fcm_token, platform)`. Endpoints `/auth/*`, `/me/wishlist`, `/devices`. Products stay shared: two users watching the same URL means one scrape.
- **Push:** a `PushNotifier(Notifier)` that looks up the users who wishlist the product and sends to their devices. `MonitorService` already takes a list of notifiers, so no monitoring changes are needed.
- **Versioning:** if a breaking change is ever needed, add `/v2/...` routes alongside the current ones.
- **Database:** SQLite is fine for one server. For multiple API instances, move `database/` to PostgreSQL. The API and services only use the `Database` methods, not SQL, so only that layer would change.
