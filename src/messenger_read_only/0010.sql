-- Find every scoped copy of a typed media object without scanning the retained ledger.
-- Duplicate native values are expected across accounts, sources and posts.
CREATE INDEX media_native ON media(native);
