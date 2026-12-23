-- Optional sender snapshot for one staged native update. Existing batches replay without it.
-- The signed peer key, public handle and visible label expire with the parent update.
CREATE TABLE inbox_senders (
    account TEXT NOT NULL,
    position INTEGER NOT NULL,
    sender_id TEXT NOT NULL,
    sender_username TEXT,
    sender_display_name TEXT,
    PRIMARY KEY(account,position),
    FOREIGN KEY(account,position) REFERENCES inbox(account,position) ON DELETE CASCADE
);
