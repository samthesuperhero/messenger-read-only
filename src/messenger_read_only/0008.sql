-- Per-account refresh tickets. Only a complete scan may acknowledge tickets
-- captured before starting I/O. checked is Unix seconds of last publication.
CREATE TABLE directory_state (
    account TEXT PRIMARY KEY REFERENCES accounts(id),
    requested INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    -- Departure generation invalidates any scan already in flight.
    revoked INTEGER NOT NULL DEFAULT 0,
    checked REAL
);
-- Only current group/channel membership metadata. usernames is a JSON list
-- of active public handles. Neither messages nor access hashes belong here.
CREATE TABLE directory (
    account TEXT REFERENCES accounts(id),
    source TEXT NOT NULL CHECK(source GLOB '-[1-9]*' AND substr(source,2) NOT GLOB '*[^0-9]*'),
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('group','supergroup','channel')),
    usernames TEXT NOT NULL,
    PRIMARY KEY(account,source)
);
-- Keep existing registrations, delivery history and routes intact during
-- upgrades and departures. Unverified registrations confer no monitoring.
CREATE VIEW active_sources AS
SELECT s.* FROM sources s JOIN directory d USING(account,source);
