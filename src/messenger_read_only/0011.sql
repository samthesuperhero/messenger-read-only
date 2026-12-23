-- An absent marker enables existing and newly registered account/source pairs.
-- Both keys are the original text identifiers. Only explicit enable removes a marker.
CREATE TABLE disabled_sources (
    account TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY(account,source),
    FOREIGN KEY(account,source) REFERENCES sources(account,source)
);
-- Operator visibility is independent of transient upstream directory membership.
CREATE VIEW enabled_sources AS
SELECT s.* FROM sources s LEFT JOIN disabled_sources x USING(account,source)
WHERE x.source IS NULL;
-- Keep grants durable but exclude disabled pairs from consumer operations.
CREATE VIEW enabled_routes AS
SELECT r.* FROM routes r JOIN enabled_sources USING(account,source);
-- Network monitoring also requires a current directory entry.
DROP VIEW active_sources;
CREATE VIEW active_sources AS
SELECT s.* FROM enabled_sources s JOIN directory d USING(account,source);
-- Pending callbacks carry both scope keys in the immutable envelope, including
-- pre-upgrade events. Filter before limiting the queue so other sources can run.
CREATE VIEW dispatchable_deliveries AS
SELECT d.rowid AS queue_position,d.* FROM deliveries d
WHERE d.done=0 AND d.abandoned=0 AND NOT EXISTS (
    SELECT 1 FROM disabled_sources x
    WHERE x.account=json_extract(CASE WHEN json_valid(d.body) THEN d.body END,'$.account_id')
      AND x.source=json_extract(CASE WHEN json_valid(d.body) THEN d.body END,'$.source_id')
);
