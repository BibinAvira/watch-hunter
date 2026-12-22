# Adding limited editions by hand

For announcements Watch Hunter cannot read automatically (Casio, G-Shock, Sonata, Fastrack pages block automated access; Instagram and newsletters are never scraped). You read the page in your own browser and enter what it says.

## Rules
- **`source_url` and `confidence` are required.** The URL must be `https`.
- **Only enter what the page states.** Leave other fields out; they are stored as "unknown". Never estimate a date, price or edition size.
- `confidence`: `confirmed` = the brand's own page or announcement. `reported` = a retailer or news site. `rumoured` = community talk only. A `confirmed` entry whose URL is not on the brand's own domains is stored as `reported`.
- Times need a UTC offset, India is `+05:30`: `"sale_datetime": "2027-01-05T12:00:00+05:30"`. If only a date is shown use `"sale_date": "2027-01-05"`.
- The brand must already exist in `sources.json` (Casio, G-Shock, Sonata, Fastrack, Titan and others are there).
- Adding the same watch again, or one a news feed already found, **merges** into one record: unknown fields are filled, stated values are never overwritten (a conflict is written into `notes`), confidence only goes up.

## Easiest: the add-by-URL helper
Open the page in your own browser, copy the text that describes the watch, save it to a file (or pipe it in), then:
```
python -m tools.add_url --url https://www.casio.com/in/... --brand Casio --title "<name as shown>" --text-file page.txt          # preview
python -m tools.add_url ... --save                                                                                          # append to curated_releases.json
```
The tool never fetches the URL. Size, INR price, reference and sale date are used only when the text states exactly one candidate (several = left unknown, pick with `--size/--price/--reference/--sale-date`); the evidence quote is an exact phrase from your text. `confirmed` is lowered to `reported` off the brand's own domain. After `--save`, commit and push `curated_releases.json`; the scheduled job imports it and sends the alert.

## Logging community talk (Reddit, forums)
Watch Hunter does not read Reddit automatically (its robots.txt blocks automated access; only the official API is allowed and that needs Reddit's approval). Read the thread yourself, copy the relevant text, then:
```
python -m tools.add_url --community --url https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --brand Casio \
    --title "<watch name as people call it>" --text-file thread.txt --save
```
`--community` stores it with source type `community` and confidence **`rumoured`**, always (the importer enforces this even if you write `confirmed` by hand). If an official or news source later confirms the same watch, the record merges and its confidence goes up. Quote only what the thread says; a number someone mentions in a comment is a rumour, not a fact. Do not paste usernames or personal details.

## Option 1: edit `curated_releases.json` (reviewed in git)
```json
{
  "entries": [
    {
      "brand": "Casio",
      "title": "<name exactly as the page shows it>",
      "reference": "<reference code if shown>",
      "edition_size": 5000,
      "price_inr": 12995,
      "sale_channel": "boutique",
      "source_url": "https://www.casio.com/in/watches/gshock/products/collection/special/",
      "confidence": "confirmed",
      "evidence_quote": "<the exact words on the page>"
    }
  ]
}
```
Entries are imported by `python -m intel.run --task curated` and by the scheduled `--task all` job. New ones trigger the usual Telegram alert. Also optional: `status` (only if the source says so, e.g. `sold_out`; statuses only move forward) and `product_url` (a product you already watch, so its stock history drives `on_sale`/`sold_out` automatically). Fields: `brand`, `title`, `model`, `reference`, `edition_size`, `price_inr`, `announce_date`, `sale_date`, `sale_datetime`, `sale_channel` (`brand_site | boutique | retailer | raffle | pre_order | other`), `region_available_in_india`, `source_url`, `confidence`, `evidence_quote`, `notes`.

## Option 2: `POST /admin/releases`
Set `ADMIN_API_KEY` on the server (a separate secret from `API_KEY`). With no key set the endpoint is **off** (503).
```
curl -X POST https://<host>/admin/releases -H "X-Admin-Key: $ADMIN_API_KEY" -H "Content-Type: application/json" \
  -d '{"brand":"Casio","title":"...","source_url":"https://...","confidence":"reported"}'
```
`201` created, `200` merged into an existing record, `400` unknown brand, `401` wrong key, `422` invalid entry.
