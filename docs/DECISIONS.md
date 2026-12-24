# Project decisions

## D001 — Product scope

Confirmed by operator brief on 12.12.2026. Build `messenger-read-only` with modules in one long-running backend incorporating HTTP and Telethon. Start empty. Support account registration, per-account chat and channel subscriptions, and verbose state inspection through a CLI with a Bash wrapper. Deliver live creations, edits and observed deletions plus historical backfill to consumer HTTP endpoints. Keep consumer terminology provider-neutral and preserve native payload structure where practical. Provide a detailed Markdown contract. Use Moscow local time, Russian dates and a 24-hour clock. This records the requested scope. Verification awaits implementation.

## D002 — Deployment and acceptance

Pending operator selection on 12.12.2026. The kit requires a named deployment release and explicit development SELinux mode. Codex proposes the empty-state startup and CLI report as the first observable check before credentialed delivery testing. The operator will select the release, mode and acceptance scenario before capability selection.
### D002 update — 12.12.2026

Operator selected Fedora Linux 43, confirmed SELinux is always disabled during development, and approved the first acceptance check: start the complete backend without accounts or subscriptions, verify HTTP readiness and observe both zero counts through the Bash CLI. The target conflicts with the kit's Fedora Server 44 minimum and current-stable rule. Fedora lists Server 45 for download. Release reconciliation and architecture await the operator. The other two decisions are settled.
### D002 resolution — 12.12.2026

The operator explicitly retained the existing Fedora Linux 43 x86_64 target and approved the deployment target exception after considering Fedora Server 45. This overrides the Fedora release requirement for this product only. The copied registry and validator retain their Fedora Server 44 floor, so selection validation is expected to reject this target. Actual runtime compatibility requires separate host verification. The previously accepted SELinux setting and empty-state acceptance check stand.

## D003 — Dedicated host tests

Pending operator selection on 12.12.2026. The proposed package would exercise service-user access and installed runtime behavior on each install and update. The lighter option retains mandatory lifecycle, readiness and first-operation checks. The operator selects the option before implementation.
### D003 resolution — 12.12.2026

The operator selected the dedicated host test package. Every install and update, including unchanged reruns, must execute the installed release's checks and apply the kit's per-warning CLI decision policy. Host verification is pending implementation.

## D004 — HTTP delivery and backfill initiation

The brief selects inbound HTTP and outbound delivery to consumer-owned live and backfill endpoints. Consumer-initiated versus local operator-initiated backfill determines who can reach the listener and how requests must be authorized. The operator owns this choice and selection of the optional WebSocket interface.

On 12.12.2026 the operator selected both entry points. An authenticated consumer can request a depth in days for its own subscriptions, and a local operator can request backfill through the CLI. Both deliver historical posts to the configured consumer backfill endpoint. The WebSocket selection remains open.

On 12.12.2026 the operator explicitly disabled WebSockets. Live changes use outbound HTTP to consumer endpoints. This completes D004.

## D005 — Durable application state

Pending operator decision on 12.12.2026. PostgreSQL would store subscription and routing records, pending deliveries and backfill checkpoints transactionally. The operator would own the cluster and backups, with product-owned schema migrations. A single-host file-backed design would require an explicit crash recovery and backup design. The operator selects whether to enable PostgreSQL and, if selected, the server major (17 or later).

### D005 resolution — 12.12.2026

The operator disabled PostgreSQL and explicitly permitted SQLite as a project-specific stack extension. Use Python's standard-library `sqlite3` for local application state, including subscriptions, delivery attempts and backfill checkpoints. The planned schema and recovery tests must cover interrupted migrations, restarts during delivery and resumption of backfill. Record the host SQLite runtime in the deployment manifest when verified. This decision authorizes the storage design. Implementation and host verification are pending.

## D006 — Broker selection

On 12.12.2026 the operator explicitly disabled RabbitMQ. The planned backend delivers to consumer HTTP endpoints and tracks pending deliveries in SQLite under D004 and D005.

## D007 — External integrations

Telethon user accounts are required by the operator brief. Optional external model inference and token-based bot access await explicit selection.

On 12.12.2026 the operator disabled both optional integrations. Telethon user accounts remain selected for read-only monitoring.

## D008 — Diagnostic captures

On 12.12.2026 the operator disabled protected diagnostic captures. The planned CLI status report and sanitized journald logging cover routine monitoring. No capture storage or capture-management interface is selected.

## D009 — Deployment profile identifiers and interfaces

Pending explicit confirmation of the proposed service identifier `messenger-read-only` and browser frontend toggle. The project name is confirmed. The proposed CLI/API-only scope follows the operator's modules-only brief. The copied kit fingerprint is `sha256:d2135dea0be967e8c8b0930b3f98ed1aed466e6a13e0593a7cab4393a671bfd8`.

On 12.12.2026 the operator confirmed the service identifier and disabled the browser frontend. D009 is resolved.

## D010 — Consumer ingress

Pending operator selection. The service requires authenticated consumer backfill requests. Using an existing operator-managed TLS proxy with a loopback backend or terminating TLS in the backend changes the binding, certificate ownership, access tests, deployment inventory and removal procedure. The operator selects the ingress arrangement before those documents are finalized.

On 12.12.2026 the operator selected local consumers only for the current release. Bind the inbound API to 127.0.0.1 and retain per-consumer authorization. Any future external ingress requires a separate selection. This choice concerns inbound requests. Consumer callback destinations retain their operator-configured routing.

## D011 — On-demand attachment bytes and expiry

On 12.12.2026 the operator selected metadata with an authenticated download endpoint, lazy upstream reads and erasure after configurable idle days. Interpret two months as 60 elapsed days by default. Cache hits refresh the idle clock. A startup and hourly sweep removes expired bytes while protecting active readers. Both live and historical deliveries use stable attachment references. Behavior is specified and awaits runtime verification.

## D012 — Proposed Python dependency closure

Pending operator approval on 12.12.2026. The Linux CPython 3.14 proposal in STACK.md lists 23 artifacts, versions, purposes, published licenses and SHA-256 values for the selected runtime, packaging and test stack. Telethon 1.46.0 requires pyaes, which only publishes a source archive. Propose an isolated build and review of the wheel before deployment. The release host's RPM inventory remains separately verifiable. No dependency was installed or added to a lock.

On 12.12.2026 the operator approved the exact D012 Python closure, CPython 3.14 and isolated pyaes wheel build. Host package verification remains pending.

## D013 — Release 0.1.0 implementation choices

On 12.12.2026 Codex used port 8765 on IPv4 loopback, opaque local account labels, signed decimal source IDs, distinct per-consumer API and callback secrets, and a private per-account session file. The source owner keeps one active client per session. Existing-session maintenance takes an exclusive service lock. Attachment references include account, source, post and native media version. Cache eviction uses elapsed days with a default of 60. Operator approval D012 covers the 23 Python artifacts and isolated pyaes build. Verified with local fixtures and real loopback HTTP. A disposable Fedora host and an operator-authorized test account are needed to finish deployment and upstream acceptance.
## D014 — Offline installer bootstrap, 13.12.2026

The reported RPM query failed without exposing which package was missing. Use the approved D012 pip wheel after verifying its build-lock hash, create the release venv without ensurepip and remove the redundant host pip wheel requirement. Preserve mandatory host inventory checks and surface the exact missing package or failed query. No third-party versions change.

## D015 — Strict upstream no-mutation policy, 13.12.2026

The operator requires deny-by-default upstream RPCs. The generic login prompt could authorize a bot before the application rejected it. Restrict interactive phone login to existing human accounts on fresh private sessions. Publish a verified generation through one SQLite transaction. Keep existing paths valid until explicit replacement. Never log out remotely during cleanup.

The operator accepted data-center routing for attachments. Permit export of the existing authorization and a single import on a restricted secondary connection during a requested download. This affects authorization state without editing content, changing membership or acknowledging reads. Deny CDN reupload, bot authorization and unreviewed RPCs. Local storage and consumer HTTP delivery remain in scope.

## D016 — Phase A production correctness, 13.12.2026

Operator approved Phase A and the full regression plan. Preserve D015 and the pinned dependencies. A handler-only retry cannot protect against process loss. Use an account-scoped SQLite inbox for relevant native updates, sequential dispatch with explicit failure propagation and a checkpoint barrier across the entire batch. Verify identity before replay and reconnect catch-up. Signal gaps that exceed available history. Reject unsafe signed source IDs and isolate malformed jobs. Use supported still-photo selectors and deliberately discard secondary update copies. Keep callback policy, data retention, download quotas and envelope changes for B/C. Exercise current guarantees now and record pending limits as test specifications. Verification follows in DEVLOG.

## D017 — Phase B unattended operation, 13.12.2026

The operator requested Phase B and regression coverage. Adopt the proposed 7/30/90-day retention periods and 8 global downloads, 2 per account, 1 scan per account, 100 open jobs and 4 callbacks per consumer. Preserve D015 and D016. Blocked deliveries remain retryable indefinitely because local endpoints can recover after configuration fixes. Only an explicit, individually confirmed operator action under the service lock may abandon a failed event. Keep abandoned distinct from acknowledged. Expire job keys with terminal jobs, retain deduplication IDs through the configured horizon and while referenced by retained jobs. Existing rows start aging at migration to avoid guessing missing timestamps. Keep post and media attribution. Protect credentials by deleting unpublished local candidates and reporting possible upstream authorization. Limit queue saturation by recovering through the existing checkpoint path. Additional queue, retry and blocking defaults are implementation choices documented in OPERATIONS. Phase C ordering and envelope changes remain deferred. Verification follows in DEVLOG.

## D018 — Phase C consumer reconciliation, 13.12.2026

The operator requested Phase C and its regression coverage. Follow NETWORK.md for compatible pre-1.0 additions. Release and contract 0.1.4 keep envelope version 0.1, existing IDs, native payloads, endpoints and retry bytes. New envelopes include source_sequence, message_created_at, message_edited_at and delivery_mode. Allocate one durable, positive observation number per account and source for each newly routed event inside its fan-out transaction. A retained delivery anchors the sequence through body pruning. Keep the counter after event expiry. Never assign invented historical order to old rows.

Arrival time and local sequence alone cannot establish upstream chronology. Use an absorbing deletion marker, edit evidence, source revision time, event kind and deterministic ties for each scoped post. Consumers keep their own idempotent projection. Include a tested reference outside the definition-only bundle. This preserves the read-only boundary and parallel callbacks. Missing history and same-second updates still limit what can be inferred. Verification follows in DEVLOG.

## D019 — Operator quick start, 13.12.2026

The operator requested install, update, account, source and consumer commands from the repository directory as root or via sudo. Use a root Bash shell and a session-local shortcut to invoke the installed CLI through runuser. This preserves service ownership of state and sessions and works with a private checkout. Use `./messenger-read-only` under the operator’s chosen directory as requested. No runtime, dependency or deployment change.

## D020 — Existing memberships only, 13.12.2026

The operator approved discovery within one named account and explicitly excluded cross-account search. The daemon owns the only live session and reads existing memberships with the unchanged RPC allowlist. Use private SQLite metadata and refresh tickets to keep the CLI out of session files. Exclude direct messages, inaccessible entities and invitations. Confirm interactive selections even for one match. Require a complete post-selection scan for both registration forms and route grants. Roll back both changes if a combined grant fails.

Keep the default interval at 60 minutes. Suspend collection on observed departures and directory misses, retain registered routes and resume on verified reappearance. Already collected deliveries and cached media keep their existing lifecycle. Unreported departures are detectable only on a subsequent scan. Release 0.1.5 preserves the consumer wire format. No new dependency, feature selection or host path.

## D021 — Recovery boundaries and frozen dependency baseline, 14.12.2026

The operator prioritized review findings 4, 6 and 1. Reauthorization transfers committed positions only after the candidate verifies the existing human identity. A replacement can still be published when a prior position is unusable, with a possible gap stored in the same transaction as the session pointer. Channel-difference access failures suspend the affected source and record a gap before the client forgets the position. Carry the safe position through directory rechecks while available. Keep the gap visible after recovery, because upstream access and retained history limit what a successful retry can establish. Purge the exact scoped authorization export from the pinned primary sender's pending and queued state when the export call exits. The existing account schema and callback envelope cover these changes.

The operator froze the current runtime, build and test dependency versions and their exact transitive closure. The existing hashes and wheel artifacts remain the D012 baseline. Future changes require a full review and explicit operator approval. Fedora package versions remain tied to the exact installed and approved host receipt. The release's own package advances to 0.1.6. Other review findings remain on the development roadmap.

## D022 — Defer follow-up review work for initial production, 14.12.2026

The operator chose to keep the follow-up review in the development roadmap. Initial production is expected to have two accounts, several chats run by humans, and low traffic. Under those assumptions, inbox replay after departure, missing startup checkpoints and callback oversubscription are low-probability cases for this rollout. The roadmap records the failure conditions and work to revisit as operating experience changes.

## D023 — Include existing one-to-one cloud chats, 14.12.2026

The operator explicitly approved one-to-one chats with people and bots as sources for discovery, registration, subscriptions, live updates and backfill. This supersedes the direct-message exclusion in D020. Keep the verified human session and existing RPC allowlist. A bot can be the peer in a verified existing dialog. Discovery does not start a bot or contact a peer. Exclude Saved Messages, Secret Chats, deleted accounts and incomplete peer records. Use the positive marked user ID within the owning account and require the same source registration and consumer grant as for groups or channels. Migration 0009 widens the directory table while preserving existing source keys, grants and refresh tickets. Resolve numeric peers by exact account-session keys to keep equal raw IDs in different peer namespaces distinct. Dependencies and the consumer envelope remain fixed.

## D024 — Self-contained consumer handover, 14.12.2026

The operator requested a copyable provider-neutral contract for a consumer's coding agent. Use the existing contract directory as the handover so it can carry the canonical HTTP guide, an agent prompt, acceptance scenarios, schemas and synthetic fixtures together. Keep operator and upstream implementation detail in the product repository. Consumer agents can implement against the wire and run offline tests from the handover alone. This changes documentation and examples with release 0.1.7 and envelope 0.1 unchanged.

## D025 — On-demand source details, 16.12.2026

Accepted. The operator selected the full field bundle C and mandatory account and signed source IDs. A directory-only response lacks biographies and group settings. Use three additional read-only profile methods through verified clients, check active subscriptions on both sides of the read and project selected fields only. Do not persist full results or expose unrelated peers. Keep the existing database and envelope 0.1. Ship the additive endpoint and handover together in 0.1.8 under D024. See the development log for verification.

## D026 — Cross-account attachment downloads, 21.12.2026

Accepted for 0.1.9 per operator request. Supersede the public scoped reference in D013 for new descriptors. Use the stored typed native identity as one string in id and the download path. A bare number risks collisions between photos and documents and loss of integer precision. Keep scoped keys privately for cache isolation and legacy requests. Index native identities in migration 0010, retain all existing rows and queued bodies, and resolve downloads only through current grants. Test migration failure and retry, type separation, repeated objects, unavailable copies and grant changes. Restore the matching database backup on downgrade. No dependency changes.

## D027 - Reversible source visibility, 23.12.2026

Use account-scoped signed IDs and exact registered labels to avoid affecting another account. Numeric selectors prefer IDs with an explicit label override. Reject ambiguity. Keep pause markers separate from membership, grants and messages so discovery cannot undo a pause. A consumer-scoped enabled list supports filtering historical rows without deleting them. The operator must identify the external UI and XLSX checkout for integration. No dependency or deployment selection changes.

## D028 - One-time folder registration, 23.12.2026

Operator approved the 0.1.11 plan. Use account-local snapshots and signed peer IDs so overlapping folders, shared lists and duplicated names cannot cross account boundaries. Register selected or all previewed new members once. Automatic synchronization could silently expand monitoring or discard intentional registrations. Preserve explicit pauses, labels and grants. Require affirmative confirmation or explicit --all --yes. Keep notification reads scoped to inherited category defaults. Incomplete resolution blocks the affected import. Use the existing Telethon and SQLite stack without dependency changes.

## D029 - Folder review fixes F01–F04, 23.12.2026

Keep 0.1.11 and migration 0012. Bind names to IDs across refreshes to prevent accidental registration after title reuse. Select unattended batches after a fresh scan and verify apparent interactive no-ops. Keep the post-confirmation check for interactive changes. Account authorization, policy and rate-limit failures must reach supervision before ticket acknowledgement. Bound each inherited notification lookup to two seconds within the existing eight-second network budget to isolate slow categories. No new dependencies, deployment selections or consumer changes.

## D030 - Folder identity and account isolation in 0.1.12, 23.12.2026

The operator requested F05–F08. An unattended numeric selector needs an independently supplied exact title because a deleted ID can return with a different meaning. Keep case-insensitive unique title selectors and allow explicit confirmation of interactive renames. Reuse of both ID and title is indistinguishable from a membership change. Retry missing or incomplete cache entries once while keeping any known ID binding. Keep temporary transport key loss local to the account, preserve its session and defer history retries. Distinguish local read-policy denial from revoked credentials to prevent unnecessary sign-ins. Retain the selected stack, migration 0012 and consumer wire format.

## D031 - One-time folder subscriptions in 0.1.13, 23.12.2026

The operator requested all or selected grants and combined registration with subscription. Limit subscribe to enabled registrations. Allow source-add with --consumer to create missing registrations and grant existing enabled ones in one transaction. Use the existing recipient, account and signed source key and preserve unrelated routes, pauses and labels. Reuse folder safeguards, retain unavailable identities through failed scans and reject conflicting rendered names to reduce the risk of unintended disclosure. No ongoing synchronization, history change, schema change or dependency change.

## D032 - Folder identity and HTTP review fixes F09–F12, 23.12.2026

The operator requested all four review fixes in 0.1.13. Bind unattended grants to an independently specified ID and title so retries cannot silently follow a moved name. Keep interactive title selection and registration-only compatibility. Reject repeated selectors before any command executes. Normalize names for canonical matching and use additional lossy comparisons only to reject ambiguity. Preserve raw exact-title checks and joined emoji. Handle temporary transport key loss through existing HTTP error codes and authorized attachment alternatives. No changes to dependencies, schema, history processing or the consumer wire contract.

## D033 - Mongolian variation selectors in 0.1.13, 23.12.2026

Include U+180B, U+180C, U+180D and U+180F in the F11 ambiguity check. These nonspacing marks fall outside the two variation selector ranges previously handled. Omit them only when testing for collisions. Preserve original spelling for display, storage and exact numeric folder guards.

## D034 - Sender attribution in 0.1.14, 23.12.2026

Expose sender_id, sender_username and sender_display_name as an additive group on envelope 0.1 so consumers can display attribution without parsing native payloads. Use the signed peer key to distinguish publishing identities from people. Keep names out of event IDs because they can change. Use only data already visible to the registered account. Capture the three fields transactionally with live input because serialized updates lose their associated peer objects. Avoid a permanent participant directory or extra network reads.

## D035 - Service logging in 0.1.15, 24.12.2026

The operator requested opt-in DEBUG to distinguish temporary profile failures. Keep INFO by default. Use the existing INI and environment precedence and structured journal, consistent with D008. Record only validated identifiers, fixed outcomes, exception classes and numeric context. Raw upstream errors, payloads and credentials could expose private information. Keep library debugging disabled and preserve public error codes. No dependencies or storage changes.

## D036 - Account profile pacing in 0.1.16, 24.12.2026

The operator requested service-side throttling after a burst of 30 successful reads followed by a 29-second flood wait. Choose one outstanding profile read per account and a minimum one-second start interval as a conservative local default. Provider limits may vary. Share mandatory waits across all sources and consumers of that account and persist deadlines across restarts. Keep the existing 503 body and add Retry-After for cooldown and queue admission failures. Log transitions at INFO for diagnosis without detailed request logs. Leave other operations and separate consumer implementations untouched.
