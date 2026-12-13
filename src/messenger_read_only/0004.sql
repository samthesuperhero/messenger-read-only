-- A NULL generation keeps the original per-account session path after upgrade.
-- A validated generation identifies a private directory with its own SQLite sidecars.
-- Publishing the pointer and the user identity in one transaction protects prior sessions.
ALTER TABLE accounts ADD COLUMN session_generation TEXT CHECK(session_generation IS NULL OR (length(session_generation)=32 AND session_generation NOT GLOB '*[^0-9a-f]*'));
