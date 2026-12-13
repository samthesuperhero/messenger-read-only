# Messaging aggregator HTTP contract

**Consumer contract 0.1.3.** These interfaces are implemented in release 0.1.3. Paths, field names and mock values in the examples are literal. All example IDs, message content and filenames are synthetic. Treat real IDs as opaque strings.

## Connections and authorization

The consumer connects to the operator-supplied HTTP port on IPv4 loopback (`127.0.0.1`) on the service host. The operator configures each consumer's two callback URLs, assigns subscriptions and provisions a distinct bearer credential for its API calls. Requests cannot override callback URLs. Send credentials in the Authorization header. Local processes can reach the listener, so the backend checks the credential and consumer scope on every subscription and job request. Callbacks use a separate destination-specific credential. Control messages and callback bodies use UTF-8 JSON. Attachment GET responses stream binary data.

## Request history

Send `POST /v1/backfills` with a consumer-generated `Idempotency-Key` header and a JSON object.

```json
{"account_id":"a1","source_id":"s1","depth_days":3}
```

IDs are JSON strings, including numeric-looking IDs. Both IDs must identify a subscription assigned to the authenticated consumer. Supply a whole number of days between 1 and 3652058. The service fixes the upper time bound when it accepts the job. A depth of three selects posts created in the preceding 72 hours, including the lower bound and excluding the upper bound. Each result represents the post as available during the scan. Historical versions and already-removed posts can be unavailable.

The key must contain 1 to 255 characters. The JSON body limit is 16 KiB. A successful request returns HTTP 202 and a job reference, for example `{"job_id":"j1","state":"queued"}`. Persisting the job precedes acceptance. Resending the same key and arguments for that consumer returns the same job. Reusing the key with different arguments returns HTTP 409. The operator CLI submits the same job on behalf of a named consumer.

A consumer may have 100 unsettled jobs by default. At capacity a new request returns HTTP 429 with error code `pending_job_limit`. Wait for work to settle before retrying. Matching idempotent retries still return the original job. The operator can tune this limit. A job and its key normally expire 30 days after scanning ends and all callbacks settle. After cleanup the status endpoint returns 404 and the same key can create a new job.

Poll `GET /v1/backfills/j1` using the returned job ID. Expect HTTP 200 with `job_id`, `state` and integer `delivered_count`. States are `queued`, `running`, `blocked`, `completed` and `failed`. Completion means the scan finished and every queued result was acknowledged. An empty result set can complete successfully.

A blocked job has pending callbacks needing attention and includes integer `blocked_count`. For example, `{"job_id":"j1","state":"blocked","delivered_count":20,"blocked_count":2}`. Continue accepting retries for this job. A corrected endpoint can recover without submitting a new job. Explicit operator abandonment counts as a failed delivery. Once the scan and remaining deliveries settle, a job with abandoned callbacks fails with error code `delivery_abandoned`. A scan failure takes precedence and already queued deliveries may continue. Only acknowledgments count toward `delivered_count`.

## Receive live and historical deliveries

Implement two HTTP POST handlers at the configured URLs. The live handler receives `post.created`, `post.edited` and `post.deleted` events as changes are observed. The backfill handler receives `post.snapshot` events. All four use the same envelope. This example is a deletion.

```json
{
  "version": "0.1",
  "event_id": "e1",
  "kind": "post.deleted",
  "account_id": "a1",
  "source_id": "s1",
  "post_id": "101",
  "observed_at": "12.12.2026 14:34:00",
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
| observed_at | When the aggregator observed the change or snapshot. All formatted timestamps use Europe/Moscow and DD.MM.YYYY HH:mm:ss in 24-hour time. |
| job_id | Backfill job ID for snapshots. Null for live changes. |
| payload | Native message object for creations, edits and snapshots. Preserve unfamiliar fields and nested type discriminators. A deletion carries its post identity even if the former payload is unavailable. |
| attachments | Array of downloadable file descriptors. Empty for deletions and posts without downloadable files. The same descriptor shape applies to live changes and historical snapshots. |

## Download an attachment

A descriptor provides an opaque ID and a path relative to the aggregator's own API origin. Metadata can be unknown. Example descriptor:

```json
{"id":"f1","download_path":"/v1/attachments/f1","filename":"recording.ogg","media_type":"audio/ogg","size_bytes":null}
```

Use an authenticated `GET` on the supplied path. A successful response is HTTP 200 with raw bytes and the media type, or `application/octet-stream` when unknown. Treat filenames as display metadata. Never append them directly to a storage path. The service checks current subscription access on every GET, including cache hits. A reference identifies the same attachment version across retries. A replacement file gets a new reference.

Receiving a callback does not fetch the file. The first authorized GET retrieves it on demand, so the initial response can take longer. Subsequent downloads reuse the cached copy. The operator sets the idle retention period in days (default 60). Once the file has been idle beyond that period, cleanup erases its cached bytes. The same path can fetch it again while the file is available at its source. Listing metadata and receiving duplicate callbacks do not extend retention.

Errors before the binary response starts use the JSON error envelope. HTTP 401 indicates invalid credentials. HTTP 404 covers unknown references and missing subscription access. HTTP 403 (`attachment_transfer_denied`) means the required transfer method is prohibited. Skip automatic retries and report the attachment reference to the operator. For an authorized reference, HTTP 410 (`attachment_unavailable`) means the original version is permanently unavailable. HTTP 503 (`attachment_temporarily_unavailable`) permits retry after a temporary source, storage or account failure. A truncated response may be retried using the same path.

The live feed reports observed changes. Removal notices can lack reliable source attribution. The service may deliver a deletion only when it can associate it with the subscribed source. Live delivery can overlap with a historical scan. A snapshot is an observation, and its arrival order alone cannot establish that it supersedes a live edit or deletion.

## Acknowledgments and failures

Authenticate the callback, commit the event or recognize a previously committed event ID, then return a 2xx status. A timeout after commit can cause another attempt with the same ID. Return 429 with Retry-After for temporary throttling or 503 for temporary unavailability. The service retries transient failures with bounded backoff. Authorization failures require operator intervention. The sender does not follow callback redirects.

API errors use a stable JSON envelope, for example `{"error":{"code":"invalid_depth","message":"Supply a positive whole number of days."}}`. Use HTTP 400 for invalid input, 401 for missing or invalid credentials, 404 for unknown or inaccessible subscriptions and jobs, 409 for conflicting idempotency keys and 503 for unavailable durable storage. Retry an ambiguous job submission with its original key.

Local monitoring uses `GET /health` for liveness, `GET /ready` for readiness (200 or 503) and `GET /version` for release metadata. Zero configured accounts is a valid ready state. Operational probes expose no subscriptions, credentials or message content.

## Consumer implementation details

Obtain the API credential and the independent callback credential from the operator. Send the API credential using the Bearer authentication scheme. Compare the callback Authorization value to the expected Bearer credential before processing the body. Callback destinations use HTTPS or HTTP on numeric loopback. Follow download paths against the original API origin. Credentials belong in headers.

Native payloads use an underscore field for object type, optional null fields, nested arrays and objects. Binary metadata uses base64. Native datetime values and the envelope observation time use Moscow time. Some native numeric identifiers can exceed the exact integer range of JavaScript Number. Use a lossless JSON reader when preserving those values. Store the envelope identity strings exactly. An edit supplies the observed current post object. Process a deletion by its three-part post identity. Service messages can carry an action instead of message text. Album members arrive as individual messages and may share a native grouping identifier.

Normal callback success is any 2xx response. The sender waits up to 30 seconds per attempt and uses exponential retry delays starting at one second, capped at 300 seconds by default. Credential rejection waits 300 seconds or the configured local cap if lower. A longer numeric Retry-After of up to nine digits overrides the local delay. An operator can request an immediate retry. Redelivery uses the same event ID. Jobs survive restart. A permanently inaccessible source can yield a failed job with error code source_unavailable. A stored source that cannot be represented for a scan yields a failed job with error code `invalid_source`. Ask the operator to check the source registration before submitting a new request. A temporarily offline account can leave a job queued. HTTP callbacks can complete in a different order from upstream observations.

By default up to four distinct requests can be in flight for a consumer. Handle concurrent callbacks atomically by event ID. Redirects and client errors other than 408, 425 and 429 mark a delivery blocked immediately. Other failures mark it blocked after five unsuccessful attempts by default. Blocked deliveries continue retrying until acknowledged or explicitly abandoned. There is no automatic pending payload expiry. The sender retains settled event IDs for at least 90 days by default. Consumers should enforce their own durable deduplication horizon.

The definition-only contract bundle includes an example event, machine-readable routing information and JSON Schemas. Pin the contract revision alongside the integration and accept additional envelope fields. [Event schema](../contract/event.schema.json) · [Backfill request](../contract/backfill.schema.json) · [Topology](../contract/topology.json) · [Example event](../contract/example-event.json)
