-- Terminal loss of access must be visible to the requesting consumer.
-- NULL means the job may still progress. Codes are sanitized and carry no upstream identifiers.
ALTER TABLE jobs ADD COLUMN failure TEXT;
-- Keep per-consumer retry/authorization failures visible in operator status.
ALTER TABLE deliveries ADD COLUMN last_error TEXT;
