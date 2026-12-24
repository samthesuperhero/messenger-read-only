# Account integration

The operator registers an existing Telegram user account through the local CLI. Telethon authenticates with an application ID and a protected application hash. Registration may require a one-time code and account-specific second factor. The installer must support zero accounts without prompting for these credentials. Supply them when enabling the first account.

Assign each account an opaque local identifier and store its session under a private account-specific directory. Keep sessions and SQLite sidecars accessible only to the service identity. Registration and service restart must coordinate session ownership. Reuse existing authorized sessions, report revoked sessions through CLI status and await explicit reauthorization. Handle temporary disconnects and server-directed waits per account.

Monitor only configured sources accessible to each account. Limit upstream actions to authentication and reads. Scope edits and deletions to a verified source before delivery. The handler matches unscoped deletion notices only to an unambiguous previously observed nonchannel post on the same account. Sources can omit deletion updates entirely. New-message, service-action, edit and deletion handlers are tested with synthetic account transports. Real credentialed verification remains pending.

## Provisioning

Use Telethon 1.46.0. Register the API application with the operator account and place its numeric ID in the account section of /etc/messenger-read-only/config.ini. The API hash is a single UTF-8 value in the file selected by api_hash_file. Operators running the following commands in a root shell can provision the initial hash without passing it as a command-line argument. The noclobber option protects an existing file.

```bash
umask 077
(set -o noclobber; systemd-ask-password "Application API hash" > /etc/messenger-read-only/secrets/telegram-api-hash.secret)
chown root:messenger-read-only /etc/messenger-read-only/secrets/telegram-api-hash.secret
chmod 0640 /etc/messenger-read-only/secrets/telegram-api-hash.secret
systemctl restart messenger-read-only.service
```

For a new label use `account-add primary` as in the README. At a local terminal enter `+` followed by 7–15 ASCII digits including country code, then the numeric code and any requested two-step password. No spaces or punctuation. Bot tokens and malformed numbers fail before connection. There is no signup or generic login fallback. New accounts appear on the next two-second poll.

To replace a revoked or incorrect session for an existing label, run as root using the same registered human identity. Keep the service running for normal discovery and source registration.

```bash
systemctl stop messenger-read-only.service
sudo -u messenger-read-only /opt/messenger-read-only/current/bin/messenger-read-only account-add primary --reauthorize
systemctl start messenger-read-only.service
```

A failed attempt preserves the previous registration. Retry with a fresh candidate after correcting the cause. Local cleanup cannot undo a code request or completed login. Review unexpected or superseded authorizations in the owner’s official client, including legacy bot sessions left by earlier versions. Take care to retain the current session. Once sign-in could have succeeded, the CLI warns on failure even if the final authorization result is uncertain. Check local status and review the owner’s active sessions. Never infer remote revocation from local cleanup.

When the replacement identifies the same human, the CLI copies the previous account and registered channel positions and available channel access hashes into the candidate. The candidate keeps its new authorization. Startup requests differences from the saved positions before dispatching live traffic. If a position is unavailable, the CLI warns and records `last_possible_gap` with the replacement generation.

## Conversation discovery

The verified daemon client uses the existing messages.GetDialogs permission across all folders. It indexes existing cloud chats with people and bots from full User dialog entries with usable access hashes, plus eligible Chat and Channel dialogs. Saved Messages, Secret Chats, deleted accounts, incomplete peer records and inaccessible or departed groups are excluded. Search uses display names or titles and active handles. Public links select by username and private channel post links select by marked channel ID. A public preview, invitation, contact or arbitrary ID alone confers no access. The bot is the other party in a conversation read by a registered human session.

Private chats share the account's update checkpoint with basic groups. Incoming and outgoing messages, edits and observed deletions are delivered only for registered source and consumer pairs. Backfill reads the existing peer's history using its exact account-local identity. The allowlist used for these operations is unchanged.

## Strict read-only policy

The daemon never prompts or signs in. The daemon defers update dispatch until the registered human ID matches. The RPC allowlist excludes sending, editing, deleting, reactions, typing, explicit presence changes, view increments, read acknowledgments, joining, leaving, profile changes and logout. Protocol acknowledgments and server observations of connections may still occur.

An authorized attachment cache miss may require [authorization in another data center](https://core.telegram.org/api/datacenter). The service transfers the existing account authorization for that connection. When the export call exits, the service removes that specific request from the primary sender's queue and pending replay state. A packet already handed to the transport can still arrive. The secondary sender is restricted to file reads and keepalives after the handshake. CDN redirects and reuploads are blocked.

The integration uses account-scoped new-message, raw service-action, edit and deletion handlers. A revoked authorization appears in status as reauthorization_required. Check connectivity and the private application credential file if the state shows connection_or_configuration_error. Store each session under /var/lib/messenger-read-only/sessions in its own private label directory. Never export a session through the HTTP API. Only test real authorization on an operator-supplied account. Envelope creation and edit timestamps come from the already decoded native payload. Local source counters require no extra account requests.

On automatic reconnect the client verifies the human identity before requesting catch-up. Dialog discovery can initialize missing channel positions while preserving existing account and channel positions. Recovery depends on prior positions, access hashes and available history. See [ingestion recovery](OPERATIONS.md) for status fields and limitations. Download transports discard secondary update copies and keep protocol acknowledgments. Still photos use the selected rendition type, including progressive sizes. Empty or incomplete transfers fail before cache publication. The default queue holds 2048 native batches per account. If the sender cannot enqueue another batch, the service records a possible gap, stops advancing the session checkpoint and reconnects for difference recovery. Upstream retention still limits recovery.

If a monitored channel difference reports private or invalid access, the service records a possible gap, suspends collection and requests a fresh membership scan. After verified reappearance with a usable hash, catch-up can retry from the retained position. The gap timestamp remains available for operator review.

## Profile reads in 0.1.8

The client additionally permits users.GetFullUser, messages.GetFullChat and channels.GetFullChannel for on-demand details. Use the exact account session for private and channel peers and the raw chat number for basic groups. Full replies can include other users, private contacts and invite data. Project only the requested entity and selected metadata. Never forward the native result. Account visibility and server limits apply.

## Folder discovery in 0.1.11

The verified daemon reads messages.getDialogFilters alongside unrestricted dialog enumeration. It ignores the default tab. Custom and existing shared lists use marked peer IDs and preserve pins first. Explicit exclusions win, then explicit inclusions, then regular category rules for bots, contacts, other users, groups and broadcasts. Remaining entries follow dialog scan order. Archive exclusion uses folder ID 1. Unread tests use message counts, unread marks and mentions. An unarchived mention can bypass mute exclusion. Only server-visible state is available. Transient client UI state and changes between reads may affect comparisons.

When a peer has no explicit mute override, account.getNotifySettings may read only the user, chat and broadcast defaults, cached per scan. No per-peer notification request, folder mutation or invite acceptance is authorized. The database retains titles and eligible IDs without access hashes, notification settings or raw filter objects. Compare rule combinations, archived chats and unread counts on a live approved account before relying on client parity.

Folder metadata and inherited notification reads share an eight-second network deadline. Each category lookup gets at most two seconds. A failed category stays unavailable for that scan and affects only filters that require its value. Filters using explicit overrides or unrelated rules can still resolve. Session, policy and rate-limit failures propagate to account supervision before publication and leave pending refresh tickets outstanding.

## Account isolation in 0.1.12

A transport AuthKeyNotFound error can be temporary. The supervisor reports auth_key_unavailable and retries after 30 seconds with the same session. Affected backfill pages remain pending. PolicyDenied reports policy_denied and retries after 300 seconds. This local guard failure calls for a configuration or code review. Explicit revoked-session responses still report reauthorization_required. Folder readers propagate these failures to supervision without publishing a new snapshot.

## Folder access in 0.1.13

Subscription and combined registration use the existing verified daemon directory and local routes. No additional upstream permissions are needed. When a folder list cannot be read, the last known names and IDs remain private and unavailable for selection until refresh succeeds. Use numeric IDs and fixed exact titles for unattended grants. Review interactive selections when both identifiers could have been reused.

Unattended folder grants require a fixed numeric folder ID and an exact expected title for every attempt. The CLI rejects ambiguous title selectors even when invisible formatting differs. A temporary missing session key during a consumer read follows the existing retryable HTTP response contract.

## Message senders in 0.1.14

Use the message sender and matching batch or history entity. Compact outgoing updates use the verified user. Incoming direct messages and broadcast posts can use their implicit peer. If the entity is missing, check the verified self profile or same-account dialog directory by signed ID. A group participant outside the directory may have only an ID. Do not infer an individual from post_author, forwarded credits or an administrator posting as a channel. No additional RPCs are issued.

## Profile reads in 0.1.16

Full profile lookups share an account lock. Both FloodWaitError and FloodPremiumWaitError pause subsequent profile reads for the indicated seconds, with a one-second minimum. Replacing the live client does not clear this account pause. Directory scans, history, live updates and downloads retain their existing policies. See [profile cooldowns](OPERATIONS.md#profile-cooldowns).
