-- One-off data repair, no schema change.
-- The first live run recorded every old product of the brand stores as a news-style "limited edition" with guessed
-- model names (e.g. "Seiko Watch India Pvt Ltd") and duplicates. Store products are now recorded by their own title and price,
-- and only when live. Remove what the old logic created from Shopify stores, and forget those stores' snapshots so the next
-- poll re-baselines them with the corrected rules. News/Titan/curated editions are untouched.
DELETE FROM limited_edition_sources WHERE source_id IN ('dwc-shopify','seiko-in-shopify','bwc-shopify','jwc-shopify','timex-in-shopify','justintime-shopify')
  AND limited_edition_id NOT IN (SELECT limited_edition_id FROM limited_edition_sources WHERE source_id IS NULL OR source_id NOT IN
      ('dwc-shopify','seiko-in-shopify','bwc-shopify','jwc-shopify','timex-in-shopify','justintime-shopify'));
DELETE FROM limited_editions WHERE id NOT IN (SELECT limited_edition_id FROM limited_edition_sources);
DELETE FROM release_events WHERE dedupe_key LIKE 'news:%' AND source_url IN
  (SELECT url FROM news_items WHERE source_id IN ('dwc-shopify','seiko-in-shopify','bwc-shopify','jwc-shopify','timex-in-shopify','justintime-shopify'));
DELETE FROM news_items WHERE source_id IN ('dwc-shopify','seiko-in-shopify','bwc-shopify','jwc-shopify','timex-in-shopify','justintime-shopify');
DELETE FROM catalogue_snapshots WHERE source_id IN ('dwc-shopify','seiko-in-shopify','bwc-shopify','jwc-shopify','timex-in-shopify','justintime-shopify');
