# Backend architecture

One systemd service owns the HTTP listener, outbound HTTP delivery, account sessions and SQLite state. The CLI is a short-lived operator entry point. Account registration must support interactive authentication without an interactive prompt in the service. A single active client owns each authorized account session.

The upstream module checks exact request classes before resolution and again at the primary sender, including nested protocol envelopes and batches. Only the interactive provisioning task can use the current phone authorization step. The monitor releases queued updates after identity verification and handler registration. An admitted download task may export authorization for a guarded secondary file connection. No other secondary client is allowed. The policy applies to upstream application calls. SQLite writes, cache management and outbound consumer requests remain necessary.

Migration 0004 adds a nullable session generation. A NULL value resolves the legacy file. Registration closes a new candidate before publishing its generation and identity together. Failed attempts remove only unpublished candidate directories. An older release refuses a database with an unknown migration.

An account subscription identifies both the account and the monitored source. Each observed change is recorded transactionally with pending deliveries for the consumers subscribed to that source. Each destination acknowledges independently. Retrying an ambiguous delivery must reuse the same event identifier so a consumer can deduplicate. A slow consumer must not block ingestion or delivery to another consumer.

Consumer API requests and operator CLI requests use the same backfill job model. The worker records progress and delivers available history to each consumer's configured backfill endpoint. Keep account credentials, session state and operator-only metadata outside the consumer envelope. Format envelope times using Europe/Moscow, in Russian day-month-year order and 24-hour time.

Bind the inbound API only to IPv4 loopback. Authenticate each consumer independently and permit access only to its assigned subscriptions and jobs. The deployment owns no public ingress, proxy or TLS termination. External access requires a later deployment and authorization review.

The service must become ready with an initialized database and zero accounts. Empty configuration is a normal operating state. The first acceptance scenario checks both HTTP readiness and the CLI counts. The empty-state operation has passed locally with the real listener and CLI. Upstream account transport is fixture-tested. Fedora systemd deployment and live account traffic require host verification.

## Attachment cache

Store version-specific attachment identity and its account/source/post association in SQLite when recording the event. The live and backfill pipelines enqueue metadata only. On an authorized cache miss, resolve the attachment through the owning account, refresh a stale upstream file reference if needed and verify the media identity before downloading. Coalesce concurrent misses for the same attachment. Stream to a private temporary file on the cache filesystem and publish it by atomic rename after a complete transfer. Readers must never open partial bytes.

Use a service-owned directory at `/var/cache/messenger-read-only/attachments/` with mode 0700 and files with mode 0600. Generate internal filenames from service-assigned keys. Keep the cache independent of account sessions and durable subscription state. Reconcile orphan temporary files and missing cache entries after restart.

Set `[media] cache_idle_days` to a positive whole number, default 60. Measure elapsed 24-hour periods using persisted timestamps. A successful first fetch initializes the idle clock. Opening a cached file for an authorized download refreshes it. Denied requests, ingestion and metadata access leave it unchanged. Sweep on startup and hourly. Serialize eviction with reader acquisition, skip active fetches and streams, and recheck the cutoff before unlinking. Remove expired bytes while retaining the version-specific reference. Restart recovery must tolerate a crash between unlink and index update. Tests must cover shared first fetch, failed transfer cleanup, authorization on warm and cold paths, the exact cutoff, active readers, changed retention, restart and re-fetch after eviction.
