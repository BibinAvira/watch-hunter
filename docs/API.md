# Watch Hunter API

Reference for building a client, such as the planned Flutter app. The live, always-current schema is served by the API itself:

- Interactive docs: `GET /docs`
- OpenAPI 3 JSON: `GET /openapi.json`. You can generate a typed Dart client from it, e.g. with `openapi-generator generate -g dart-dio -i http://<host>/openapi.json`.

Version: `1.0.0` (also returned by `/health`).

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
