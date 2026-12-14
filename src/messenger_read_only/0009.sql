-- Extend the per-account discovery snapshot to private dialog peers. Positive
-- user IDs identify people and bots; negative marked IDs identify chats and
-- channels. Keep the existing source keys, routes, and refresh tickets.
DROP VIEW active_sources;
CREATE TABLE directory_next (
    account TEXT REFERENCES accounts(id),
    source TEXT NOT NULL CHECK(
        (kind IN ('private','bot') AND source GLOB '[1-9]*' AND source NOT GLOB '*[^0-9]*')
        OR (kind IN ('group','supergroup','channel') AND source GLOB '-[1-9]*' AND substr(source,2) NOT GLOB '*[^0-9]*')
    ),
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    -- JSON array of active handles. Access hashes stay in the account session.
    usernames TEXT NOT NULL,
    PRIMARY KEY(account,source)
);
INSERT INTO directory_next SELECT account,source,title,kind,usernames FROM directory;
DROP TABLE directory;
ALTER TABLE directory_next RENAME TO directory;
-- A source is active only when discovery has verified the same account/peer.
CREATE VIEW active_sources AS
SELECT s.* FROM sources s JOIN directory d USING(account,source);
