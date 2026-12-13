-- One non-expiring high-water mark per account/source pair. Update it in the
-- same SQLite transaction as fan-out, inbox processing or the page cursor.
CREATE TABLE source_sequences (
    account TEXT NOT NULL,
    source TEXT NOT NULL,
    last_sequence INTEGER NOT NULL CHECK(typeof(last_sequence)='integer' AND last_sequence>0),
    PRIMARY KEY(account,source),
    FOREIGN KEY(account,source) REFERENCES sources(account,source)
);
-- Keep the number even after acknowledged payloads are stripped. The existing
-- primary key starts with event and supports replay lookup across consumers.
-- NULL denotes legacy deliveries. Never rewrite their queued or retried bytes.
ALTER TABLE deliveries ADD COLUMN source_sequence INTEGER CHECK(source_sequence IS NULL OR (typeof(source_sequence)='integer' AND source_sequence>0));
-- Keep the first observation epoch separate from each recipient's queue age.
ALTER TABLE deliveries ADD COLUMN source_observed_at REAL CHECK((source_observed_at IS NULL)=(source_sequence IS NULL));
