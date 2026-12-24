# Deployment inventory

This inventory describes the implemented Fedora Linux 43 x86_64 deployment. The operator confirmed initial readiness and empty status on 0.1.0. The 0.1.16 update awaits host verification. The service assumes SELinux disabled. Its consumer API binds to IPv4 loopback and the product owns no firewall or proxy configuration. The examples below use the literal consumer label `reader`. Replace it with the registered label. The shell variable `cli` points to the installed wrapper. Set `event` to one exact 64-character event ID from that consumer's failure list, never a job ID or token.

The operator chooses the physical checkout path. A release directory name is the full verified Git revision. Lifecycle backup, staging and report names use the journal's generated run ID. Per-account and per-consumer path components are opaque locally assigned IDs. Verify actual paths against the root-owned manifest before recovery or [manual removal](UNINSTALL.md).

| Resource | Owner and mode | Lifecycle |
| --- | --- | --- |
| Checkout install, update and scripts/host-check | Checkout owner, 0755 | Run install/update as root from the verified checkout root. Run the host helper from its scripts directory. Preserve operator edits. |
| Checkout deploy, scripts, migrations/config, config.example.ini and requirements-{runtime,build,test}.lock | Checkout owner, directories 0755 and data 0644 | Ship reviewed templates, migrations and approved exact dependency artifacts per release. |
| messenger-read-only account and primary group | Dedicated system identity with login disabled | Create once, record UID/GID and verify ownership on reruns. |
| /opt/messenger-read-only/releases and /opt/messenger-read-only/current | root:root, directories 0755, release data 0644, executables 0755 | Stage immutable release per revision, including venv and host-tests, then switch current atomically. Retain the previous release for recovery. |
| /etc/messenger-read-only/config.ini | root:messenger-read-only, parent 0750, file 0640 | Validate candidate configuration before activation. Store nonsecret settings and secret references. |
| /etc/messenger-read-only/secrets | root:messenger-read-only, directories 0750, files 0640 | Protect telegram-api-hash.secret and per-consumer API and callback credentials. Use separate per-consumer directories and credentials for each direction. Preserve bytes on update. |
| /var/lib/messenger-read-only/state.sqlite3 | Service account, parent 0750, database and SQLite sidecars 0600 | Durable application state including temporary native inbox payloads. Protect as message content. Back up consistently with SQLite backup facilities. Verify migration ledger and recovery before activating consumers of the schema. |
| /var/lib/messenger-read-only/sessions | Service account, directories 0700, files 0600 | Each account owns a separate subdirectory with telegram-user.session and SQLite sidecars directly for legacy sessions or under a 32-digit lowercase hexadecimal generation directory. Exclude from ordinary backups. |
| /var/cache/messenger-read-only/attachments | Service account, private directories 0700, files 0600 | Create at provisioning, lazily populate on authorized GET. The startup and hourly sweep erases expired bytes. Keep disposable cache out of durable backups. |
| /run/messenger-read-only | Service account, 0750 | systemd RuntimeDirectory for ephemeral runtime state. |
| /var/lib/messenger-read-only-lifecycle | root:root, directories 0700, files 0600 | Maintain manifest.json and state.json. Record config migrations, retained sibling backups, per-run backups, staging and host-test reports. Preserve evidence for pending recovery. |
| /run/lock/messenger-read-only-lifecycle.lock | root:root, 0600 | Serialize install, update and mutating helpers. |
| /etc/systemd/system/messenger-read-only.service | root:root, 0644 | Run the current release as the dedicated service identity. Validate readiness after activation. |
| journald | Host-managed | Write sanitized service status. Keep raw content, session credentials and access tokens out of logs. |

## Configuration and recovery

Set the positive integer `cache_idle_days` under `[media]` in config.ini. The default is 60. Count elapsed days from successful fetch or authorized download access. The next sweep applies the active value. A shorter retention period can make existing files eligible immediately. An expired file can be fetched again through an intact attachment reference. A restart must reconcile interrupted writes and remove abandoned partials before reporting cache consistency.

Keep live consumer metadata delivery independent of downloads. Inspect account state and source availability when an authorized attachment fetch fails. A missing local cache file is recoverable through a new source read. Revoked upstream credentials require operator reauthorization.

## Provision a local consumer

These root-shell examples create fresh credentials for the literal consumer reader. Distribute its API credential and independent callback credential using the consumer's existing secret-provisioning process. The aggregator reads the API credential on consumer-set and persists its digest. It reads the callback credential when delivering. Noclobber prevents accidental replacement.

```bash
install -d -o root -g messenger-read-only -m 0750 /etc/messenger-read-only/secrets/reader
umask 077
(set -o noclobber; /usr/bin/python3.14 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/messenger-read-only/secrets/reader/api.secret)
(set -o noclobber; /usr/bin/python3.14 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/messenger-read-only/secrets/reader/callback.secret)
chown root:messenger-read-only /etc/messenger-read-only/secrets/reader/{api,callback}.secret
chmod 0640 /etc/messenger-read-only/secrets/reader/{api,callback}.secret
```

Use consumer-set again after rotating either credential or changing callback destinations. Register each additional consumer with its own files and route grants. The CLI source-add and subscribe commands take effect without restarting the service.

## Effective configuration and inventory additions

Built-in values are overridden by config.ini and then process environment variables, for example MESSENGER_READ_ONLY_MEDIA__CACHE_IDLE_DAYS. The systemd unit uses config.ini. Restart after INI changes. server.port accepts 1 through 65535. storage.state and storage.cache must be absolute paths writable under the unit sandbox. account.api_id defaults to an unconfigured zero; first account registration requires a positive application ID. account.api_hash_file points to a private single-line credential. media.cache_idle_days accepts positive integers.

The checkout wheelhouse carries approved wheels and the release artifact. requirements-product.lock pins the application wheel. The installed release includes bin/messenger-read-only, requirements-{runtime,build,product}.lock, READY, REVISION, host-tests/check.py and venv. The application state directory also contains registration.lock and service.lock. These locks are stable inodes released by the OS on process exit. SQLite sidecars follow database or session ownership. Config migration 1 preserves local settings and adds missing defaults. On a changed configuration it saves the original bytes in the protected run backup. Temporary config candidates live under /etc/messenger-read-only and staging unit verification runs under the lifecycle run directory.

On failed activation inspect the root-only state.json, manifest.json and per-run report. Correct the failed prerequisite and rerun the same lifecycle command. The prior release is retained under releases. A pending database migration is retried under a writer lock and applied checksums are verified. For backup or restoration, stop the service and close operator CLI sessions, save the consistent durable state including any SQLite sidecars, and handle sessions separately as encrypted privileged credentials. Verify restoration to an isolated directory with the same release before reopening traffic. The cache can be regenerated on demand.

## Host package admission

The deployment environment is created with `venv --without-pip`. The installer checks the bundled pip wheel against requirements-build.lock and uses that wheel to install the pinned build tools offline. The host can omit python3-pip-wheel. On RPM failure, repeat the printed read-only query and resolve named missing prerequisites before retrying.

The Linux lifecycle queries the installed RPM owners of its required tools and the SQLite, Python, trust and timezone packages. It obtains full NEVRAs, repository IDs and licenses from the local DNF package inventory. A verbose dry run prints the inventory before provisioning. On the first actual run, or after a change to that exact set, complete the [full dependency review](DEVELOPMENT.md#dependency-review) before confirming approval. The receipt is /var/lib/messenger-read-only-lifecycle/rpm-inventory.txt, owned by root with mode 0600. Uninstall removes it with the lifecycle directory. Missing prerequisites require the operator to supply approved Fedora packages. The application updater does not upgrade the OS.

Account status includes the last successful connection and last observed live event, formatted in Moscow time. A separate service heartbeat is updated at ten-second intervals and cleared on clean shutdown. Read these alongside the unit state after an unclean exit.

## Ingestion recovery

Use the operator CLI `status` and the service journal together. The HTTP readiness check does not certify every account’s ingestion. The following fields are per account.

- `ingestion_failed` means a batch failed. The supervisor normally reconnects after 15 seconds. Inspect disk space, SQLite availability and sanitized journal events. A storage failure can prevent status updates, so check for `state_write_failed` as well.
- `pending_updates` counts staged entries, including any already dispatched within an incomplete batch. A persistent count after restoring storage can indicate a reproducible payload failure. Preserve the database and matching sessions for diagnosis. Do not delete inbox rows or advance session positions manually.
- `last_possible_gap` records the most recent detected staging failure, unavailable known channel hash, truncated difference, incomplete reauthorization checkpoint or channel-difference access failure in Moscow time. It remains visible after recovery. A `channel_access_gap` journal entry identifies the account and source. Inspect affected sources and consider a backfill for the period. Missing historical revisions and deletions may be irrecoverable.

## Conversation directory

Leave the service running. See [operator examples](../README.md#4-find-and-monitor-a-conversation). Each search, refresh, registration and grant requires one account label. `account-dialogs` and `source-find` read the latest local snapshot, which can be stale while offline. One-to-one chats show as `private` for a person or `bot` for a bot. Name matches ignore case. Use @ for exact usernames. Links are parsed locally. No global search, invite resolution or account switching occurs.

Set `directory_refresh_minutes` under `[account]` to an integer from 1 to 2147483647, default 60. The environment variable `MESSENGER_READ_ONLY_ACCOUNT__DIRECTORY_REFRESH_MINUTES` overrides the INI value. Restart the service to apply changes. Startup scans precede monitoring. Reconnect schedules a scan. Explicit `source-refresh`, `source-add` and `subscribe` request a fresh scan through the running account. The daemon checks requests every second. Dialog enumeration has 120 seconds and optional folder reads have eight more. The CLI waits up to 138 seconds. On failure check the account state and retry after recovery. A late refresh cannot register anything on its own.

Check `directory_checked` in Moscow time, account state and each source’s `member_at_last_check`. That field reports whether the source appeared in the current verified directory, including for private chats. Observed group departures suspend collection immediately. An unreported change or disappearance of a private chat can take until the next scan to detect. A missing source retains its configuration and routes and resumes on verified reappearance. Previously queued deliveries and cached bytes follow existing policies. History jobs can fail with `source_unavailable` and cold attachments can be unavailable. Discovery metadata stays in private SQLite state and is never served to consumers.

Copy the signed decimal ID from `account-dialogs`. A valid number alone grants no access. A job with `invalid_source` is terminal. Correct the registration and submit a new job with a fresh idempotency key.

## Delivery controls

Run as root using the installed wrapper. The list returns up to 100 failed pending events in event ID order, including job ID, attempts, sanitized reason and Moscow timestamps. Use `--after` with the last returned event ID for another page. Inspect the destination and correct the cause before retrying.

```bash
cli=/opt/messenger-read-only/current/bin/messenger-read-only
sudo -u messenger-read-only "$cli" status
sudo -u messenger-read-only "$cli" delivery-list reader
read -r -p 'Exact failed event ID to retry: ' event
sudo -u messenger-read-only "$cli" delivery-retry reader "$event"
```

Retry schedules the existing work immediately and keeps the event ID, attempt count and error state until the next result. A running attempt may finish first. An operator retry can override a requested cooldown. The dispatcher continues automatic retries for blocked deliveries. Redirects and HTTP 4xx except 408, 425 and 429 block on the first failure. Other failures block at the configured attempt threshold. Fix credentials for HTTP 401/403 and verify endpoint paths or schema for persistent 4xx responses.

**Permanent abandonment discards one failed payload.** Use only when that specific consumer should never receive it again. Stop the service first to exclude in-flight callbacks. This briefly interrupts all accounts. Abandonment cannot retract a request already processed by the consumer. Confirm the exact ID independently. The operation leaves a deduplication record, does not count as an acknowledgment and leads to job failure when remaining work settles. Restart the service even if the command is rejected.

```bash
cli=/opt/messenger-read-only/current/bin/messenger-read-only
sudo -u messenger-read-only "$cli" delivery-list reader
read -r -p 'Exact failed event ID to permanently discard: ' event
systemctl stop messenger-read-only.service
sudo -u messenger-read-only "$cli" delivery-abandon reader "$event" --confirm
systemctl start messenger-read-only.service
sudo -u messenger-read-only "$cli" status
```

## Resource limits and retention

The additive configuration migration supplies absent options. Use positive integers in config.ini and restart after edits. Retention uses elapsed 24-hour days. A shorter lifetime can apply immediately at restart.

| Section | Option | Default | Meaning |
| --- | --- | ---: | --- |
| retention | payload_days | 7 | Clear acknowledged bodies after this many days from acknowledgment. |
| retention | job_days | 30 | Remove terminal jobs and idempotency keys after scanning ends and every delivery settles. |
| retention | dedup_days | 90 | Keep settled IDs at least this long from settlement and while their job exists. Must cover payload_days. |
| limits | downloads_global | 8 | Concurrent upstream attachment cache misses. |
| limits | downloads_per_account | 2 | Concurrent upstream reads for one account. |
| limits | scans_per_account | 1 | Concurrent backfill pages on distinct jobs for an account. |
| limits | jobs_per_consumer | 100 | Unsettled jobs, including blocked jobs. Matching retries still work at capacity. |
| limits | callbacks_per_consumer | 4 | Concurrent live and history HTTP requests combined per destination. |
| limits | updates_per_account | 2048 | Waiting native update batches. Saturation logs queue_saturated and triggers checkpoint recovery. |
| delivery | block_after | 5 | Failed attempts before marking a transient error blocked. |
| delivery | retry_max_seconds | 300 | Local retry cap. Longer numeric Retry-After values can extend it. |

The sweep runs at startup and hourly. Unknown ages on upgraded rows start at migration. Old attempts lack precise timestamps. An unresolved delivery never expires automatically. Post attribution, inbox data and media references survive retention. Database growth can continue with new posts or a persistent backlog. Do not delete SQLite files to recover space.

Review `status` for pending, blocked and retained abandoned counts and grouped errors. Under `storage`, database_bytes is the SQLite page count times page size, reusable_bytes estimates free pages, free_bytes is available space on the database volume, pending_payload_bytes counts outstanding UTF-8 bodies, oldest_pending is Moscow time and oldest_pending_seconds is age. SQLite normally reuses freed pages internally. Retention does not guarantee filesystem shrinkage or forensic erasure.

## Consumer compatibility

When upgrading from a release earlier than 0.1.4, coordinate with consumer owners. Readers must accept additional fields on envelope 0.1 and handle older messages without the four ordering fields. Distribute the complete [consumer handover folder](../contract/README.md). Existing retry bytes and job keys survive the migration. New observations start at sequence 1 for each account and source independently. A number skipped by one destination can belong to another destination’s backfill. Gaps alone do not establish data loss.

The database now holds the counter history. Include it in the same consistent backup as pending work. A rollback, restore or replacement of durable state can reuse sequence numbers. Before resuming after such a reset, coordinate a reconciliation or rebuild with each consumer and preserve known deletion markers. A historical scan cannot recover every deleted post.

## Upgrade to 0.1.5

Before updating, preserve a consistent protected snapshot of the database and corresponding sessions with all writers stopped. Run `./update --verbose` as root in the clean tracking checkout. It fetches and fast-forwards the checkout. Verify readiness and CLI status as in the README. Migration 0004 preserves registered legacy paths. Migration 0005 adds inbox rows and gap reporting to the same database. Migration 0006 introduces lifecycle timestamps and indexes. Migration 0007 adds source counters and nullable delivery metadata without altering stored callback bodies. Migration 0008 adds the membership directory and refresh state. Existing registrations and grants remain stored. Before resuming monitoring, the daemon verifies each account’s memberships. Review inactive sources in status. Close operator CLI sessions before upgrading. Changed revisions stop the old unit before database migration. Allow time and disk space for the migration of existing deliveries. If migration or preflight fails, the unit may remain stopped. Fix the cause and rerun the updater before resuming service. Previous releases reject newer migration ledgers. Rollback requires the matching protected pre-upgrade snapshot and sessions while stopped. Preserve any newer pending work separately before restoring.

Treat every session generation as a credential. A crash or cleanup error can leave unpublished directories. Successful replacement retains prior files. With all writers stopped, compare account IDs and session_generation in the accounts table against the session tree. Preserve the active directory or legacy file and sidecars for each row. Have the owner review obsolete authorizations separately before retiring inactive files. Local deletion does not revoke access remotely.

## Upgrade to 0.1.6

Follow the protected backup and update steps above. This release uses the existing migration ledger through 0008. After reauthorization, check `status` for the account's gap marker and review the journal if a channel is suspended. A fresh verified directory scan can resume channel collection and retry differences from a saved position. Upstream access and available history still determine which events can be recovered.

## Upgrade to 0.1.9

Take the [protected backup](#upgrade-to-015) before update. Migration 0010 builds a nonunique index on stored media identities. Allow disk space and startup time for all retained attachment rows. Existing cache files and queued callbacks remain valid. Verify the version, matching IDs for the same object on two accounts, access through each granted route and a 404 for a consumer without either grant. Restore the matching pre-update database with the previous release for rollback. Older binaries reject migration 0010 and cannot serve new paths.

## Upgrade to 0.1.8

Follow the existing backup and update procedure. Upgrades from 0.1.7 keep schema 0009, configuration, credentials and callback format unchanged. For earlier versions apply the migration precautions below. Verify the release with `GET /version`. With the account online, use a granted pair and the existing API credential to check [source details](../contract/HTTP.md#look-up-source-details). Verify 404 with an ungranted consumer. Keep credentials and returned profiles out of logs. A 503 can indicate a disconnected account or a rate limit. Check account status and back off before retrying. A missing directory entry can require an operator refresh. Rollback to 0.1.7 removes this route.

## Upgrade to 0.1.7

Take the [protected database and session backup](#upgrade-to-015) before running the updater. Migration 0009 replaces the directory table and preserves its snapshot, refresh tickets, registrations and grants. Once the account is online, refresh the directory if needed and explicitly add and subscribe the desired chat. An older release requires the matching pre-upgrade database snapshot for rollback because its migration ledger ends at 0008.

## Upgrade to 0.1.10

Take the [protected backup](#upgrade-to-015) before update. Migration 0011 enables all existing registrations. Restore the previous database and release together on rollback. Deploy the consumer visibility filter before relying on hiding. Use the [CLI examples](../README.md#pause-or-resume-a-registered-source) and compare status, authenticated source lists, live traffic and exports before, during and after a pause. The service needs no restart for toggles. Subscription counts include disabled registrations. Paused jobs and pending callbacks retain their quota usage. Normal expiry and cache eviction continue. Check directory membership if an enabled source remains offline.

## Upgrade to 0.1.11

Take the [protected backup](#upgrade-to-015) before update. Apply the standard updater with the service quiesced. Migration 0012 creates empty per-account folder caches inside the existing private SQLite database. Existing registrations, pause markers and grants survive. No files, secrets, service settings or manual uninstall steps are added. Restore the previous release and matching database backup together on downgrade.

Check readiness and /version, then [list and preview a folder](../README.md#import-a-telegram-folder-once) on an approved online account. Compare eligible members against the Telegram client. Offline results carry a timestamp and warning. If folders are unavailable, verify connectivity and retry source-refresh after any rate limit clears. A successful dialog refresh can leave folder reads unavailable. Rerun folder-list to verify. Check source counts and grants before and after a confirmed selection and repeat the import to verify that it adds nothing twice. Treat folder names and CLI output as private.

Title-based imports stop if the name disappears, becomes ambiguous or moves to another ID. Review folder-list before retrying. A numeric ID follows renames. Unattended imports refresh before selection. An interactive import may need two scans if a cached empty or fully registered folder gains members before confirmation. If only some filters are unavailable, retry source-refresh later. Check account status for reauthorization or rate limiting before retrying a failed scan.

## Upgrade to 0.1.12

Take the [protected backup](#upgrade-to-015) and use the standard update procedure. For upgrades from before 0.1.11, review [migration 0012](#upgrade-to-0111). The 0.1.12 update keeps that schema, host inventory, configuration and consumer interface. Verify readiness and /version. Restore the matching previous release and backup on rollback.

Review [unattended imports](../README.md#import-a-telegram-folder-once) before resuming automation. Numeric --folder with --all --yes requires --expect-title with the exact expected title. Review mismatches manually. A lookup by unique name remains available. Check that a deliberate mismatch leaves registrations unchanged. Missing or incomplete cached folders get one refresh attempt during import. Listing and search remain local.

Check mro status for auth_key_unavailable after a transport key failure. The service keeps the session and retries after 30 seconds. Investigate persistent account connectivity and session problems before considering reauthorization. For policy_denied, check the locked client version and denied operation with the maintainer. The supervisor retries after five minutes. Keep the read-only policy intact.

## Upgrade to 0.1.16

Take the [protected backup](#upgrade-to-015) and run the standard updater. Migration 0014 adds profile cooldown deadlines to the existing ledger. Check readiness and /version. No settings or unit changes are required. For rollback restore the previous release together with its matching database and session backup. Honor any outstanding wait before resuming profile traffic on an older release.

## Profile cooldowns

Each account runs one profile lookup at a time, with at least one second between starts. At this pace 87 successful lookups on one account take at least 86 seconds. This does not guarantee a particular upstream quota. The 15-second request budget includes waiting in line. Avoid submitting a large batch concurrently.

Follow transitions as root, even at INFO.

```bash
journalctl -u messenger-read-only.service -o cat -f --grep=profile_cooldown
```

`profile_cooldown_started` includes the account and mandatory `retry_after_seconds`. Authorized profile lookups during the wait return 503 with the remaining `Retry-After` seconds without contacting the provider. Restart restores unexpired deadlines and logs `profile_cooldown_restored`. The service logs `profile_cooldown_expired` even when idle, or at startup if the deadline passed while stopped. Consumers must retry deferred lookups. Other accounts and unrelated operations continue.

Check SQLite storage and permissions for `profile_cooldown_save_failed` or `profile_cooldown_cleanup_failed`. A failed save leaves the running process protected but a restart can lose that wait. Keep the host clock synchronized for restart recovery.

## Upgrade to 0.1.15

Take the [protected backup](#upgrade-to-015) and run the standard updater. Review the [sender changes](#upgrade-to-0114) if upgrading from before 0.1.14. From 0.1.14 the updater adds missing logging defaults and preserves explicit values. No database, credential or unit changes are required. Check readiness, /version and the journal's ready event. Restore the previous release and matching backup on rollback.

## Diagnose source lookups

Run as root on Fedora 43 with 0.1.16 installed. Edit `/etc/messenger-read-only/config.ini` and change the existing level under `[logging]`. Add the section once if missing.

```ini
[logging]
level = DEBUG
```

INFO is the default. Both values are case-insensitive. The process environment override `MESSENGER_READ_ONLY_LOGGING__LEVEL` takes precedence. Other values fail configuration validation. Validate before restarting. Restarting briefly disconnects accounts.

```bash
runuser -u messenger-read-only -- /opt/messenger-read-only/current/venv/bin/messenger-read-only config-check &&
    systemctl restart messenger-read-only.service
journalctl -u messenger-read-only.service --since "5 minutes ago" -o cat -f
```

Confirm the latest `ready` record has `"log_level": "DEBUG"`. Wait for the account to come online and repeat the consumer request. Match a `source_profile` event with status 503 by Moscow timestamp, consumer, account and source. The journal cannot reconstruct details from before DEBUG was enabled.

| Journal reason | What to check |
|---|---|
| `client_unavailable` | No live account client. Check nearby account state and retry events and run `mro status` in the configured operator shell. |
| `client_changed` | The client disconnected or was replaced during the read. Retry once the account is online. |
| `TimeoutError` | Check connectivity and `elapsed_ms`. The service limits a profile lookup to 15 seconds. |
| `FloodWaitError` or `FloodPremiumWaitError` | Wait at least `retry_after_seconds` before retrying. |
| `profile_cooldown` | An earlier profile read triggered the account pause. Honor the remaining delay. |
| `profile_queue_timeout` | The request timed out before upstream admission. Reduce parallel requests and honor the retry delay. |
| `IncompleteProfile` | The upstream peer had only minimal metadata. Check account access and retry later. |
| Other exception class | Inspect the account state and numeric `errno` when present. A class alone may require further investigation. |

DEBUG also includes successful lookups, account retries and callback results. Restrict journal access because identifiers and activity are private. Press Ctrl+C to stop following the journal. Set `level = INFO`, repeat validation and restart, and confirm the latest ready event reports INFO. Stopping journalctl alone leaves DEBUG enabled.

## Upgrade to 0.1.14

Take the [protected backup](#upgrade-to-015) before updating. Migration 0013 adds temporary sender fields for pending updates in the existing database. Queued callbacks retain their original bodies. Restore the matching backup and prior release on downgrade. Check readiness and /version, then compare a permitted group post and historical snapshot with the account view. Verify sender fields reach only subscribed consumers. Review access to contact labels before rollout.

## Upgrade to 0.1.13

Take the [protected backup](#upgrade-to-015) and run the standard updater. From 0.1.12 there are no new migrations, credentials, host artifacts or consumer HTTP changes. Restore the prior release and its matching backup on downgrade. Verify readiness, /version and [folder subscriptions](../README.md#subscribe-a-consumer-to-a-folder-once) using an approved account and recipient.

Compare mro status before and after granting a small selection. Verify only the chosen enabled pairs appear for the recipient. Repeat the operation and check that no new grants appear. Verify an unknown consumer and a mismatched expected title fail without changes. Disabled pairs retain their original state. Treat previews and routes as private. Removing a chat from a folder does not revoke access.

### Folder grant safeguards

For both unattended subscription commands use the [fixed ID and exact title examples](../README.md#subscribe-a-consumer-to-a-folder-once). Supply each selector only once. Never rebuild the expected pair from the current list automatically after a failed check. Verify changes with the operator first. Interactive title selection remains available for unambiguous names. Use IDs when Unicode spelling, invisible formatting or terminal controls make names ambiguous. Registration alone can still select by title across runs.
