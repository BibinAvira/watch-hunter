# Sources

Every source in `sources.json` was checked on **2026-12-21** before use. A source can only be `enabled` if it has a `verified_on` date (the config loader refuses otherwise).

What "verified" means here:

1. **Exists and is reachable**, fetched with the project's polite client (honest User-Agent, `robots.txt` obeyed, 3 s between requests per host).
2. **`robots.txt` allows** the URL we use.
3. **Terms read for scraping clauses.** I searched each site's terms page for words like scrape, crawl, spider, robot, data mining. This is a keyword check, not legal advice.
4. A real response was recorded as a fixture in `tests/fixtures/<source-id>/` (URL, fetch time and SHA-256 in `manifest.json`).

Finding the right URLs came from web search results, not guesses.

## Enabled

| Source id | Type | What | robots.txt | Terms | Notes |
|---|---|---|---|---|---|
| `hmt-site` | html | hmtwatches.in `sitemap.xml` | `Disallow:` empty (all allowed) | No terms page linked from the home page | Phase 1 already reads this site. |
| `titan-news` | html | titancompany.in `/media/news` press-release list and `/news/<slug>` articles | allows | No scraping clause checked on this host (corporate site) | Official Titan announcements with edition sizes and INR prices in the text. **Pages show no publication date**, so dates are stored as unknown. The list also carries jewellery and eyecare stories; only watch-related slugs are fetched. First run walks back up to 25 list pages. |
| `dwc-shopify` | shopify | delhiwatchcompany.com `/products.json` | allows | **Shopify's generic clause: no "spider, crawl, or scrape"** | Kept because Phase 1 already reads this store at low volume. **Your call.** |
| `seiko-in-shopify` | shopify | seikowatches.co.in `/products.json` | allows | No scraping clause found | Official Seiko India store. |
| `bwc-shopify` | shopify | bangalorewatchco.in `/products.json` | allows | No scraping clause found | Uses a `pre-order` tag and a `published_at` date for upcoming drops (seen in the recorded fixture). |
| `ablogtowatch-rss` | rss | ablogtowatch.com feed | allows | No scraping clause found | ETag supported. |
| `fratello-rss` | rss | fratellowatches.com feed | allows | No scraping clause found | |
| `monochrome-rss` | rss | monochrome-watches.com feed | allows | No terms page found | ETag supported. Feed is published for syndication. |
| `timeandtide-rss` | rss | timeandtidewatches.com feed | allows | No terms page found | The real feed starts with blank lines before the XML declaration, so strict XML parsers reject it. The feed parser must be tolerant. |
| `curated-releases` | manual | `curated_releases.json` in this repo | n/a | n/a | For news announced only on Instagram or newsletters. |

For news feeds we store only the title, a short excerpt and the link.

## Verified but disabled (needs a decision from you)

| Source id | Why disabled |
|---|---|
| `jwc-shopify` (Jaipur Watch Company) | Reachable and robots allows `/products.json`, but the terms contain the same generic "spider, crawl, or scrape" clause as DWC. Many small-batch limited editions, so likely valuable. Enable it if you accept the same trade-off as DWC. |
| `timex-in-shopify` (Timex India) | **Terms explicitly prohibit** "data mining, robots, or similar data gathering and extraction tools". Not enabled without the owner's permission. |
| `justintime-shopify` (Just In Time) | Fine technically (Shopify, robots allows, no scraping clause). Multi-brand and large, so left off until Milestone 3 measures how big the catalogue is. |
| `reddit-watches`, `reddit-watchesindia` | `reddit.com/robots.txt` is `User-agent: * / Disallow: /`, which also covers `.rss` and `.json`. Only the official OAuth API is allowed, and no API credentials exist yet (app creation failed with "Max clients have been reached"). The existence and activity of r/watchesindia could not be verified without breaking robots.txt; only third-party mirror sites mentioned it. Other names seen in search results (r/Watches_India, r/TimeKeepersIndia) are also unverified. |

## Dropped (not in `sources.json`)

| Source | Reason |
|---|---|
| Titan shop (`titan.co.in`), Sonata (`sonatawatches.in`), Fastrack (`fastrack.in`) | The sites answer **HTTP 403** to our client (bot protection). We do not bypass that. Their `robots.txt` is readable, but the pages are not. Titan limited editions can still come in through news feeds and `curated_releases.json`. |
| `titancompany.in` RSS (`/rss.xml`) | Reachable, but it is a raw dump of site pages (the first items are financial-results notices), not a news feed. Its `/news` page is HTML press releases: a possible HTML source later. |
| Casio India (`casio.com/in`), G-Shock India (`gshock.casio.com/in`) | HTTP 403 to our client. |
| Ethos (`ethoswatches.com`) | The terms say users must not "use any robot, spider, scraper ... or other similar automated data-gathering or extraction tools". |
| Hodinkee | The terms prohibit "a robot, spider or data mining or extraction tool"; its `robots.txt` also redirect-loops. |
| Esquire India | `/rss` returns 404. No feed found. |
| Citizen India, Orient, Swatch India, Helios | I could not find an official Indian storefront through search, so nothing was verified. Add them if you have a URL. |
| Instagram, Facebook, X/Twitter | Never scraped. Use `curated_releases.json` or `POST /admin/releases`. |
| Other Indian publications (Esquire India, Indian Retailer, Outlook Luxe, Man's World) | Mentioned in search results, but I found no RSS feed. Not added. |

## Re-checking a source

```
python -m tools.record_fixture <source-id> <url>
```

re-records a real response politely. Re-verify (and update `verified_on`) if a site changes its robots.txt or terms.
