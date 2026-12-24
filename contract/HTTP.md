# Messaging aggregator HTTP contract

**Consumer contract for release 0.1.16, envelope version 0.1.** Paths and field names in the examples are literal. IDs such as `a1`, `s1`, `j1`, and `Document:9007199254741993` are synthetic and stand for the corresponding account, source, accepted job and attachment IDs. Copy real IDs exactly. URL-encode a job ID as a single path segment when building its status URL.

Live collection and backfill share subscription scope for eligible one-to-one chats, groups and channels. Existing queued callbacks can still arrive after collection stops. Both delivery endpoints may receive older envelopes while pending work drains. Implement [reconciliation](#reconcile-a-post) before using callbacks to update a current-state view.

## List visible sources

Authenticated `GET /v1/sources` takes no body. The uncached 200 response lists only this caller's enabled grants, independent of temporary upstream outages. Example response for one grant follows.

```json
{"sources":[{"account_id":"a1","source_id":"-1000000000007"}]}
```

Refresh on UI load, periodically while open and before each XLSX export. Intersect local data with the returned pairs before listing sources, searching, counting, showing messages or generating spreadsheets. Match both strings exactly. An empty array hides everything. On failure, suppress results and report an unavailable list. Keep local rows so enabling restores visibility. Discard stale selections and cached output for absent pairs.

Disabling pauses queued callbacks and scans. An in-flight callback can still arrive. Acknowledge and retain it normally without making it visible. New backfill and detail requests for that pair return 404. Existing job progress remains queryable. A shared attachment can still be fetched through another enabled grant.

## Connections and authorization

The aggregator's API binds to IPv4 loopback (`127.0.0.1`) on its host. Get the API origin and an approved network path from the operator. A remote consumer needs an operator-provided way to reach that API. The operator configures the consumer's live and backfill callback URLs, grants account/source subscriptions and provides two separate bearer credentials. Consumers can list enabled grants. Provisioning remains operator-only. Send the API credential on requests to `/v1/` and verify the callback credential on both incoming POST routes before processing the body. Send the credential as a Bearer token in the `Authorization` header. Store both secrets in the consumer's normal secret store and omit them from logs and URLs. Callback destinations use HTTPS or HTTP on numeric loopback and must be reachable by the aggregator. API request bodies and callbacks use UTF-8 JSON. Attachment responses stream binary data.

## Look up source details

Send an authenticated GET with no body. For account `a1` and channel `-1000000000007` the request path is `/v1/accounts/a1/sources/-1000000000007`. Replace the two ID segments with the exact `account_id` and `source_id` from the subscription or callback. The account starts with an ASCII letter or digit and contains up to 64 ASCII letters, digits, underscores or hyphens. The source is a canonical nonzero signed 64-bit decimal string. Keep the minus sign, omit leading zeros and never convert through floating point. Positive IDs identify one-to-one chats. Use the returned `kind` to distinguish group and channel types.

HTTP 200 returns one JSON object matching the [response schema](source.schema.json). The [five complete examples](source-examples.json) are indexed by kind for testing. The wire response contains only the selected object. A fresh profile read runs for each request. Respect `Cache-Control: no-store`. Fetch details on demand, independently of callback acknowledgment. Display names and usernames can change. Use both IDs for identity.

| Applies to | Fields and meaning |
| --- | --- |
| All | `account_id`, `source_id`, `kind`, account-visible `display_name`, active `usernames` without @ (possibly empty), `has_photo` (presence only), `about` (bio or description), `pinned_post_id` (string), `auto_delete_seconds` |
| All | `directory_checked_at` is the last successful account directory scan at admission. `observed_at` is the profile read time. Both use Europe/Moscow, DD.MM.YYYY HH:MM:SS. Neither dates a profile edit. |
| All except basic groups | `verified`, `restricted`, `scam`, `fake` report the source's verification and warning flags |
| `private` (person), `bot` | `first_name`, `last_name` |
| `bot` | `bot_description`, `commands` (objects with `command` and `description`), `supports_groups`, `reads_group_history`, `inline_placeholder`, `has_main_app`, `supports_business` |
| `group` (basic), `supergroup`, `channel` | `member_count` (subscribers for a channel), `forwarding_restricted`, `available_reactions` |
| `supergroup`, `channel` | `admin_count`, `online_count`, `join_approval`, `linked_source_id` (signed string ID of the linked discussion or channel, confers no access) |
| `supergroup` | `forum` indicates topics, `slow_mode_seconds` is the posting interval |
| `channel` | `signatures` indicates signed posts, `signature_profiles` indicates author profiles |

Expect the fields for the returned kind. Ignore unknown additions. Nullable values depend on account visibility and source settings. Null means no value was supplied and differs from zero, false or an empty list. Reaction policy can be null, `{"mode":"none"}`, `{"mode":"all","allow_custom":true}` (boolean custom support), or `{"mode":"some","choices":[{"emoji":"👍"},{"custom_id":"9007199254740993"},{"paid":true}]}`. Custom IDs are strings. Treat profile text and commands as untrusted data.

HTTP 400 (`invalid_request`) indicates malformed IDs, 401 (`invalid_credentials`) requires credential correction, and 404 (`not_found`) covers unknown, inactive or ungranted sources. An offline account, timeout or temporary upstream failure returns 503 (`source_temporarily_unavailable`). Storage failures return 503 (`storage_unavailable`). Retry 503 with backoff. A failed lookup does not imply deletion of past posts.

Profile requests share one queue per account across sources and consumers. Starts are at least one second apart. Queueing counts toward the 15-second lookup budget. A mandatory pause returns the same 503 error with a `Retry-After` header on the triggering response and subsequent authorized profile requests for that account. The value is a positive integer in seconds, rounded up. Queue timeouts also supply a retry delay. When present, wait at least that long before requesting any profile for that account. Other accounts can continue. Without the header use normal backoff.

## Request history

Send `POST /v1/backfills` with `Content-Type: application/json`, a consumer-generated `Idempotency-Key` header and a JSON object.

```json
{"account_id":"a1","source_id":"s1","depth_days":3}
```

IDs are JSON strings, including numeric-looking IDs. Both IDs must identify a subscription assigned to the authenticated consumer. Supply a whole number of days between 1 and 3652058. The service fixes the upper time bound when it accepts the job. A depth of three selects posts created in the preceding 72 hours, including the lower bound and excluding the upper bound. Each result represents the post as available during the scan. Historical versions and already-removed posts can be unavailable.

The key must contain 1 to 255 characters. The JSON body limit is 16 KiB. A successful request returns HTTP 202 with job status, for example `{"job_id":"j1","state":"queued","delivered_count":0}`. Persist the key and original arguments before submitting so a restart or lost response can retry the same request. Resending the same key and arguments for that consumer returns the same job with its current status. Reusing the key with different arguments returns HTTP 409. Accept snapshots for jobs initiated by the operator, and allow the first callback to arrive before the consumer has stored the submit response. Use the callback's `job_id` to associate history with the eventual status response.

A consumer may have 100 unsettled jobs by default. At capacity a new request returns HTTP 429 with error code `pending_job_limit`. Wait for work to settle before retrying. Matching idempotent retries still return the original job. The operator can tune this limit. A job and its key normally expire 30 days after scanning ends and all callbacks settle. After cleanup the status endpoint returns 404 and the same key can create a new job.

Poll `GET /v1/backfills/j1` using the returned job ID. Expect HTTP 200 with `job_id`, `state` and integer `delivered_count`. States are `queued`, `running`, `blocked`, `completed` and `failed`. Use bounded polling and stop on `completed` or `failed`. Completion means the scan finished and every queued result was acknowledged. An empty result set can complete successfully. History events arrive through the backfill callback, including while polling. Failed status includes a machine-readable `error` string. Already queued callbacks may still arrive after a scan failure.

A blocked job has pending callbacks needing attention and includes integer `blocked_count`. For example, `{"job_id":"j1","state":"blocked","delivered_count":20,"blocked_count":2}`. Continue accepting retries for this job. A corrected endpoint can recover without submitting a new job. Explicit operator abandonment counts as a failed delivery. Once the scan and remaining deliveries settle, a job with abandoned callbacks fails with error code `delivery_abandoned`. A scan failure takes precedence and already queued deliveries may continue. Only acknowledgments count toward `delivered_count`.

## Receive live and historical deliveries

Implement two HTTP POST handlers at the configured URLs. Start both handlers before enabling the integration or requesting backfill. The aggregator pushes `post.created`, `post.edited` and `post.deleted` to the live handler as changes are observed. It pushes `post.snapshot` to the backfill handler. Both handlers feed the same durable projection. All four event kinds use the same envelope. This example is a deletion.

```json
{
  "version": "0.1",
  "event_id": "e1",
  "kind": "post.deleted",
  "account_id": "a1",
  "source_id": "s1",
  "sender_id": null,
  "sender_username": null,
  "sender_display_name": null,
  "post_id": "101",
  "observed_at": "12.12.2026 14:34:00",
  "source_sequence": 184731,
  "message_created_at": null,
  "message_edited_at": null,
  "delivery_mode": "live",
  "job_id": null,
  "payload": null,
  "attachments": []
}
```

| Field | Consumer interpretation |
| --- | --- |
| version | Envelope contract version. Accept additive fields within this version. |
| event_id | Deduplication key stable across retries of this delivery. |
| kind | Change or snapshot type from the list above. |
| account_id, source_id, post_id | Together identify the post in the monitored account's view. Store all three. |
| sender_id | Signed decimal string identifying the sending person or publishing identity in the account view. Preserve the sign and use with account_id. Null when unknown. |
| sender_username | Public handle without the leading @, or null. |
| sender_display_name | Visible name or publishing title, or null. May contain a private contact label. |
| observed_at | When the aggregator observed the change or snapshot. All formatted timestamps use Europe/Moscow and DD.MM.YYYY HH:mm:ss in 24-hour time. |
| source_sequence | Positive signed 64-bit JSON integer. Compare numerically only within one account and source. Use lossless integer parsing. |
| message_created_at | Original post creation time from payload.date or null if unavailable. |
| message_edited_at | Source edit time from payload.edit_date or null if unavailable. Null does not prove that a post is unedited. |
| delivery_mode | `live` for creation, edit and deletion or `backfill` for a snapshot. |
| job_id | Backfill job ID for snapshots. Null for live changes. |
| payload | Message data object for creations, edits and snapshots. Preserve unfamiliar fields and nested type discriminators. A deletion carries its post identity and a null payload. |
| attachments | Array of downloadable file descriptors. Empty for deletions and posts without downloadable files. The same descriptor shape applies to live changes and historical snapshots. |

## Sender attribution

New events carry all three sender fields. Accept older deliveries with the entire group absent. A known ID can have either or both names missing. Unknown senders and deletions carry three nulls. Preserve any existing attribution on deletion.

The sender may differ from the source, including in outgoing private messages. A post published as a channel can identify only that channel. Ignore forwarded credits and free-text signatures for identity. Names may change and can reflect cached account data even for historical posts. They do not affect event identity or revision ordering. Treat them as private, untrusted display text. Escape them before rendering and never authorize by name.

## Observation sequence and compatibility

New deliveries include all four fields `source_sequence`, `message_created_at`, `message_edited_at` and `delivery_mode`. Legacy envelopes omit the entire group. A partial group violates this contract. Deletions carry null message times, null payload and no attachments. The service does not manufacture a deletion timestamp. All envelope times use the same Moscow format as `observed_at`.

One committed observation receives one sequence shared across its recipients. The first routed observation in a new account/source stream starts at 1. Committed live observations and individual history results share that counter. Two accounts watching the same source have independent sequences. Retries reuse the stored body and event ID. Replaying an observation while its sequenced delivery records survive reuses its sequence. A new observation of an identical payload after deduplication expiry may have a new sequence with the same event ID.

**Gaps are normal.** For example, an intervening snapshot may belong to another consumer. Do not wait for missing numbers, reject every event below a source-wide maximum, or infer a count of lost posts. A high sequence indicates a later observation by this installation. A historical scan can observe an older revision after a live edit. Concurrent callbacks and retries can arrive in any order. Use the per-post rules below. A restored or replaced database can rewind counters. Coordinate a projection rebuild with the operator after such a reset.

## Reconcile a post

Use a shared durable transaction for both HTTP handlers. Authenticate and validate the request, including the event kind allowed on that endpoint. Deduplicate `event_id` per consumer across both handlers. Serialize changes to the row identified by the exact string tuple `(account_id, source_id, post_id)`, including when creating it for the first time. A duplicate must not repeat application effects.

For a current-state projection keep the event with the lexicographically greatest **comparison tuple** below. Compare each item numerically unless otherwise indicated, proceeding to the next only on equality. Retain this tuple with the winning event ID even if you discard its payload.

1. **Deletion flag.** Use 1 for `post.deleted`, otherwise 0. A deletion wins even before any creation is known. Clear projected content and attachments and retain the deletion marker for the life of the identity. Late edits, creations and snapshots cannot resurrect it.
2. **Edit evidence.** Use 1 for `post.edited` or a non-null edit time, otherwise 0. For a legacy envelope read edit and creation times from `payload.edit_date` and `payload.date` when available. The kind identifies the delivery mode for old envelopes.
3. **Revision time.** Use the edit time when present, otherwise the creation time. Parse `DD.MM.YYYY HH:mm:ss` into calendar components in Moscow time. Compare chronologically, never by the original string. Missing times precede all known times. Never substitute `observed_at` or arrival time.
4. **Kind priority.** Use 3 for deletion, 2 for edit, 1 for creation and 0 for snapshot. A later dated revision in a snapshot can repair a missed edit. An equally dated snapshot cannot replace a live edit.
5. **Observation sequence.** Use `source_sequence` or 0 for a legacy event. This resolves ties between same-kind revisions with equal times. A later sequence alone cannot override the preceding rules.
6. **Stable tie-breaker.** Compare opaque event IDs in ascending byte order of their UTF-8 encoding, keeping the larger ID. For a repeated ID keep the first processed copy.

Record even a losing event as processed. If tracking backfill progress, count each distinct snapshot under its job even if it loses the projection comparison. Commit the deduplication record, projection, job progress and any downstream outbox changes atomically before returning 2xx. Return 2xx for a known duplicate or successfully processed stale observation. Return a retryable error if the transaction fails.

This rule gives consumers a deterministic preference when revision evidence is incomplete. Identical timestamps have one-second resolution. Equal-time changes, missing edit times and missing source events can make the exact historical order unknowable. Keep a separate event log if historical observations matter. A backfill never proves that an absent post was deleted.

### Worked example

The [reconciliation fixtures](reconciliation.json) contain complete synthetic callbacks and expected winners after each arrival. The first creation is a legacy delivery.

| Arrival | Sequence | Evidence | Projected winner |
| --- | ---: | --- | --- |
| edit | 1 | Edited at 01.01.2027 00:00:02 | edit |
| original | absent | Created at 31.12.2026 23:59:58 | edit |
| stale | 2 | Snapshot with no edit evidence | edit |
| edit | 1 | Duplicate event ID | edit |
| next | 3 | Snapshot edited at 01.01.2027 00:00:04 | next |
| delete | 4 | Deletion marker | delete |
| late | 5 | Snapshot arriving after deletion | delete |

## Handle message content

The event `kind` describes what happened to the post. Content is independent of the event kind. A creation, edit or snapshot can carry text, media, a service action, or an unfamiliar payload shape.

| Content | Consumer behavior |
| --- | --- |
| Plain text or caption | Read `payload.message` when it is a string. Text may be empty or absent. Treat it as untrusted text and escape it when displaying it. |
| Images, audio, video and files | Use the attachment descriptors to discover downloadable items. Classify known media from `media_type` and fall back to a generic file when metadata is missing. A post can contain both a caption and attachment descriptors. |
| Service action or unfamiliar content | Preserve the object and its type discriminator `_` when supplied. Use a generic display fallback. A valid envelope remains processable even when the consumer cannot render its content. |
| Grouped media | Individual events can share a payload grouping ID. Keep their individual post keys and receipts. Presentation may group them. |
| Edit or snapshot | Use the winning payload and attachment array as the observed revision. Apply the comparison rule to decide whether to replace the stored revision. |
| Deletion | Use the three-part post identity even when no content was previously seen. Clear the projection and retain a tombstone. |

Payloads can contain nested objects, optional null fields, base64 binary metadata and large numeric IDs. Preserve opaque data with lossless parsing or keep the original JSON bytes. Envelope identity strings and attachment references are the portable identifiers. Use the descriptor path for file data. A post can mention media without a downloadable descriptor. See [message examples](message-examples.json).

## Download an attachment

Use the full string in `attachments[].id` to deduplicate downloads across accounts, sources, posts, live events and backfills. From 0.1.9, the same native media object has the same ID everywhere. Keep the type prefix and every digit. For example, `Photo:42` and `Document:42` are distinct. Separate uploads of identical bytes can have different IDs.

Keep every post's association with the object. Coordinate concurrent downloads by ID and reuse a completed local file while it remains available. Retry failed or incomplete transfers. Never use the ID as a local filename or as authorization. Use the supplied `download_path` relative to the aggregator's API origin. Any currently granted copy can supply the object. Queued deliveries from earlier releases retain scoped IDs and working paths. Those IDs cannot deduplicate across accounts.

Example descriptor with unknown size

```json
{"id":"Document:9007199254741993","download_path":"/v1/attachments/Document:9007199254741993","filename":"recording.ogg","media_type":"audio/ogg","size_bytes":null}
```

Use an authenticated `GET` on the supplied path. Accept paths rooted at `/v1/attachments/` on the configured API origin and prevent credentials from following redirects to other origins. A successful response is HTTP 200 with raw bytes and the media type, or `application/octet-stream` when unknown. Treat filenames as display metadata. Never append them directly to a storage path. The service checks subscription access on every GET, including cache hits. A reference identifies the same attachment version across retries. A replacement file gets a new reference.

Receiving a callback does not fetch the file. The first authorized GET retrieves it on demand, so the initial response can take longer. Subsequent downloads reuse the cached copy. The operator sets the idle retention period in days (default 60). Once the file has been idle beyond that period, cleanup erases its cached bytes. The same path can fetch it again while the file is available at its source. Listing metadata and receiving duplicate callbacks do not extend retention.

Errors before the binary response starts use the JSON error envelope. HTTP 401 indicates invalid credentials. HTTP 404 covers unknown references and missing subscription access. HTTP 403 (`attachment_transfer_denied`) means the required transfer method is prohibited. Skip automatic retries and report the attachment reference to the operator. For an authorized reference, HTTP 410 (`attachment_unavailable`) means the original version is permanently unavailable. HTTP 503 (`attachment_temporarily_unavailable`) permits retry after a temporary source, storage or account failure. A truncated response may be retried using the same path.

The live feed reports observed changes. Removal notices can lack reliable source attribution. The service may deliver a deletion only when it can associate it with the subscribed source. Live delivery can overlap with a historical scan. A snapshot is an observation, and its arrival order alone cannot establish that it supersedes a live edit or deletion.

## Acknowledgments and failures

Authenticate the callback using a timing-safe comparison, commit the event or recognize a previously committed event ID, then return a 2xx status such as 204. A timeout after commit can cause another attempt with the same ID. For missing or invalid credentials return 401 or 403. For a malformed envelope or an event on the wrong callback route return 400. Return 429 with `Retry-After` in seconds for temporary throttling or 503 for temporary unavailability. The service retries transient failures with bounded backoff. Authorization failures require operator intervention. The sender does not follow callback redirects.

API errors use a stable JSON envelope, for example `{"error":{"code":"invalid_depth","message":"invalid depth"}}`. Branch on the status or `error.code`. Expect HTTP 400 for invalid input, 401 for missing or invalid credentials, 404 for unknown or inaccessible subscriptions and jobs, 409 for conflicting idempotency keys and 503 for unavailable durable storage. Retry an ambiguous job submission with its original key.

Local monitoring uses `GET /health` for liveness, `GET /ready` for readiness (200 or 503) and `GET /version` for release metadata. Zero configured accounts is a valid ready state. Operational probes expose no subscriptions, credentials or message content.

## Delivery timing

Normal callback success is any 2xx response. The sender waits up to 30 seconds per attempt and uses exponential retry delays starting at one second, capped at 300 seconds by default. Credential rejection waits 300 seconds or the configured local cap if lower. A longer numeric Retry-After of up to nine digits overrides the local delay. An operator can request an immediate retry. Redelivery uses the same event ID. Jobs survive restart. A permanently inaccessible source can yield a failed job with error code source_unavailable. A stored source that cannot be represented for a scan yields a failed job with error code `invalid_source`. Ask the operator to check the source registration before submitting a new request. A temporarily offline account can leave a job queued. HTTP callbacks can complete in a different order from upstream observations.

The default concurrency setting is four per consumer. Handle concurrent callbacks atomically by event ID, including bursts above that setting. Redirects and client errors other than 408, 425 and 429 mark a delivery blocked immediately. Other failures mark it blocked after five unsuccessful attempts by default. Blocked deliveries continue retrying until acknowledged or explicitly abandoned. Pending payloads have no automatic expiry. The sender retains settled event IDs for at least 90 days by default. Keep a durable deduplication history that covers your replay horizon and any non-idempotent effects.

Pin the contract revision alongside the integration and accept additional envelope fields. [Event schema](event.schema.json) · [Backfill request schema](backfill.schema.json) · [Topology](topology.json) · [Example event](example-event.json)
