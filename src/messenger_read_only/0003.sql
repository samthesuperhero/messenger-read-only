-- Service heartbeat, successful account connection and event activity are distinct.
-- Epoch-second columns are nullable until the first occurrence; the CLI renders Moscow time.
ALTER TABLE accounts ADD COLUMN connected_at REAL;
ALTER TABLE accounts ADD COLUMN observed_at REAL;
-- One row per deployment, updated only by the active service. Clear heartbeat on clean stop.
CREATE TABLE runtime (singleton INTEGER PRIMARY KEY CHECK(singleton=1), heartbeat REAL);
INSERT INTO runtime(singleton,heartbeat) VALUES(1,NULL);
