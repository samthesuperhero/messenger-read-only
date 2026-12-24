-- One mandatory profile pause per registered account, shared across consumers.
-- The absolute Unix deadline in seconds lets startup restore the remaining wait.
CREATE TABLE profile_cooldowns (
    account TEXT PRIMARY KEY NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
