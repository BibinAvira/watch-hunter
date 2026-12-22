-- Human-readable facts for a release event (price, "pre-order tag", countdown source ...). Nullable, additive.
ALTER TABLE release_events ADD COLUMN detail TEXT;
