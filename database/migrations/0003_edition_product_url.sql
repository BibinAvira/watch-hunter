-- Explicit link from a limited edition to a Phase 1 product page (nullable, additive).
ALTER TABLE limited_editions ADD COLUMN product_url TEXT;
