-- Migration 6 runs under the migration writer lock. All times are epoch seconds.
-- Preserve every existing payload and start unknown ages at migration time.
ALTER TABLE deliveries ADD COLUMN created_at REAL;
ALTER TABLE deliveries ADD COLUMN attempted_at REAL;
ALTER TABLE deliveries ADD COLUMN settled_at REAL;
ALTER TABLE deliveries ADD COLUMN blocked INTEGER NOT NULL DEFAULT 0 CHECK(blocked IN (0,1));
ALTER TABLE deliveries ADD COLUMN abandoned INTEGER NOT NULL DEFAULT 0 CHECK(abandoned IN (0,1) AND NOT (done AND abandoned));
UPDATE deliveries SET created_at=unixepoch(), settled_at=CASE WHEN done=1 THEN unixepoch() END,
    blocked=CASE WHEN done=0 AND (attempts>=5 OR last_error IN ('http_400','http_401','http_403','http_404','http_410','http_422')) THEN 1 ELSE 0 END;
-- Terminal time starts only when scanning has ended and no outstanding deliveries remain.
ALTER TABLE jobs ADD COLUMN finished_at REAL;
CREATE INDEX delivery_job ON deliveries(job,done,abandoned);
-- Partial indexes exclude already stripped bodies from later maintenance batches.
CREATE INDEX delivery_retention ON deliveries(settled_at) WHERE done=1 AND body<>'';
CREATE INDEX delivery_tombstones ON deliveries(settled_at) WHERE job IS NULL AND (done=1 OR abandoned=1);
CREATE INDEX delivery_waiting ON deliveries(consumer,due) WHERE done=0 AND abandoned=0;
CREATE INDEX job_lifetime ON jobs(consumer,finished_at);
CREATE INDEX job_expiration ON jobs(finished_at) WHERE finished_at IS NOT NULL;
CREATE INDEX job_scan ON jobs(account) WHERE scanned=0 AND failure IS NULL;
UPDATE jobs SET finished_at=unixepoch() WHERE (scanned=1 OR failure IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM deliveries WHERE job=jobs.id AND done=0 AND abandoned=0);
-- Either the last acknowledgment or the end of scanning may occur first.
CREATE TRIGGER finish_scan AFTER UPDATE OF scanned,failure ON jobs
WHEN (NEW.scanned=1 OR NEW.failure IS NOT NULL) AND NEW.finished_at IS NULL
BEGIN
    UPDATE jobs SET finished_at=unixepoch('subsec') WHERE id=NEW.id
        AND NOT EXISTS (SELECT 1 FROM deliveries WHERE job=NEW.id AND done=0 AND abandoned=0);
END;
CREATE TRIGGER finish_delivery AFTER UPDATE OF settled_at ON deliveries
WHEN NEW.job IS NOT NULL AND NEW.settled_at IS NOT NULL
BEGIN
    UPDATE jobs SET finished_at=NEW.settled_at WHERE id=NEW.job AND finished_at IS NULL
        AND (scanned=1 OR failure IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM deliveries WHERE job=NEW.job AND done=0 AND abandoned=0);
END;
