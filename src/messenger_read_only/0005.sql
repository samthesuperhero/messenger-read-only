-- One private, ordered batch per verified account. Native TL bytes never leave the service.
-- Delete the whole batch only after all matching deliveries have committed.
CREATE TABLE inbox (
    account TEXT NOT NULL REFERENCES accounts(id),
    position INTEGER NOT NULL CHECK(position>=0),
    payload BLOB NOT NULL,
    PRIMARY KEY(account,position)
);
-- Keep the latest suspected loss visible across reconnects. Epoch seconds, rendered in Moscow.
ALTER TABLE accounts ADD COLUMN gap_at REAL;
