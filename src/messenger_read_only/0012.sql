-- A complete directory scan increments the account generation. Folder data
-- starts unavailable on upgrade and is invalidated on failed metadata reads.
ALTER TABLE directory_state ADD COLUMN generation INTEGER NOT NULL DEFAULT 0;
ALTER TABLE directory_state ADD COLUMN folders_ready INTEGER NOT NULL DEFAULT 0 CHECK(folders_ready IN (0,1));

-- Ordered, account-local filter metadata. An unresolved filter has no members.
CREATE TABLE directory_folders (
    account TEXT NOT NULL REFERENCES directory_state(account),
    folder_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('regular','shared')),
    resolution_status TEXT NOT NULL CHECK(resolution_status IN ('ready','unavailable')),
    PRIMARY KEY(account,folder_id)
);

-- Cache signed eligible peers only. Departures and snapshot replacement
-- cascade here without changing durable registrations or grants.
CREATE TABLE directory_folder_members (
    account TEXT NOT NULL,
    folder_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY(account,folder_id,source),
    FOREIGN KEY(account,folder_id) REFERENCES directory_folders ON DELETE CASCADE,
    FOREIGN KEY(account,source) REFERENCES directory ON DELETE CASCADE
);
-- Avoid a full scan per deleted dialog during directory replacement.
CREATE INDEX folder_member_source ON directory_folder_members(account,source);
