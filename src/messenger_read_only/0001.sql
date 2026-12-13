-- The migration runner commits this schema and its checksum under one SQLite write lock.
-- Each session belongs to one opaque operator label and one upstream user.
CREATE TABLE accounts (id TEXT PRIMARY KEY, identity INTEGER NOT NULL UNIQUE, state TEXT NOT NULL DEFAULT 'registered');
-- Signed source IDs disambiguate channels, groups and private conversations.
CREATE TABLE sources (account TEXT NOT NULL REFERENCES accounts, source TEXT NOT NULL, label TEXT NOT NULL, PRIMARY KEY(account,source));
-- Only digests of API credentials and paths to callback credentials enter durable state.
CREATE TABLE consumers (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, live TEXT NOT NULL, history TEXT NOT NULL, secret_path TEXT NOT NULL);
-- Each destination receives only explicitly granted account/source pairs.
CREATE TABLE routes (consumer TEXT REFERENCES consumers, account TEXT, source TEXT, PRIMARY KEY(consumer,account,source), FOREIGN KEY(account,source) REFERENCES sources);
-- A source-scoped job freezes its observation window (Unix seconds) and descending cursor.
CREATE TABLE jobs (id TEXT PRIMARY KEY, consumer TEXT NOT NULL, account TEXT NOT NULL, source TEXT NOT NULL, depth INTEGER NOT NULL, upper REAL NOT NULL, cursor INTEGER NOT NULL DEFAULT 0, scanned INTEGER NOT NULL DEFAULT 0, request_key TEXT NOT NULL, UNIQUE(consumer,request_key), FOREIGN KEY(consumer,account,source) REFERENCES routes);
-- Persist the envelope with the delivery. done=1 is acknowledged; due is the next retry epoch.
CREATE TABLE deliveries (event TEXT NOT NULL, consumer TEXT NOT NULL REFERENCES consumers, job TEXT REFERENCES jobs, body TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0, PRIMARY KEY(event,consumer));
CREATE INDEX pending_deliveries ON deliveries(consumer,done,due);
-- Remember observed post identities for later unscoped private/small-group deletion updates.
CREATE TABLE posts (account TEXT, source TEXT, post INTEGER, PRIMARY KEY(account,source,post), FOREIGN KEY(account,source) REFERENCES sources);
-- Stable version identity survives byte eviction. access is the latest authorized byte read in epoch seconds.
CREATE TABLE media (id TEXT PRIMARY KEY, account TEXT NOT NULL, source TEXT NOT NULL, post INTEGER NOT NULL, native TEXT NOT NULL, name TEXT, mime TEXT, size INTEGER, access REAL, FOREIGN KEY(account,source) REFERENCES sources);
