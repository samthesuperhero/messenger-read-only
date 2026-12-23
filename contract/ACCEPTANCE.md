# Consumer integration acceptance

Use a local stand-in for the aggregator and synthetic credentials. Exercise the same request handlers and durable storage path the consumer will use in production. Follow the exact envelope, status codes and comparison tuple in [HTTP.md](HTTP.md).

## Sender fields

Use [message examples](message-examples.json) to test a named person, a publishing identity without a username and an unknown sender. Repeat with only the ID populated and with all three keys omitted for legacy callbacks. Ensure an edit with new names leaves post identity unchanged. Verify a deletion cannot overwrite stored attribution with nulls. Escape labels in UI and exported data.

## Live and backfill callbacks

1. Send valid creations, edits and deletions to the live POST route. Send a snapshot to the backfill route. Reject missing or incorrect callback credentials and valid events sent to the wrong route. Verify rejected requests leave storage untouched.
2. Accept both sequenced and legacy envelopes. Reject envelopes that include only part of the ordering-field group. Use [message-examples.json](message-examples.json) and [example-event.json](example-event.json) to verify text, captions, attachments and unfamiliar message data. Preserve optional and unknown data, exact string IDs and integers beyond the safe range of floating point.
3. Deliver the same event concurrently or simulate a timeout after commit and retry it. Verify both accepted copies return 2xx and storage shows one receipt and one application effect. Inject a failure before commit and verify a retryable response with no partial update. Repeat after restarting the consumer.
4. Replay every case in [reconciliation.json](reconciliation.json) and check the expected winner after each arrival. Verify that a stale snapshot cannot undo a newer edit, a tombstone prevents resurrection and a missing sequence number does not hold up other events. Send the same post ID on different accounts or sources and verify independent projections.

## Source details

1. Use the [lookup path](HTTP.md#look-up-source-details) with the API bearer credential and both exact IDs. Test both signs and the same source on two accounts. Never use the callback credential for this GET.
2. Serve each [example](source-examples.json) individually. Validate against the [source schema](source.schema.json). Check nulls, empty handles, large custom IDs, command text and reaction modes. Never infer a grant from a linked source ID.
3. Simulate 400, 401, 404 and 503. Back off on temporary failures. Confirm callback acknowledgment proceeds independently and historical posts survive failed lookups.

## Backfill requests and progress

1. Submit a valid request with the API bearer credential and a durable idempotency key. Simulate a lost response and retry with the same key and same arguments. Verify the existing job is reused. Surface a 409 when the same key is reused with different arguments.
2. Deliver a valid backfill callback before the submit response arrives and another for a job initiated by the operator. Process both without requiring a local job record first. Tie history to the exact `job_id` supplied in each callback.
3. Exercise `queued`, `running`, `blocked`, `completed` and `failed` responses. Verify backfill and live callbacks can overlap. Count a distinct snapshot even when it loses the projection comparison. Display blocked or failed progress separately from any stored results. Verify successful completion with zero results.
4. Simulate invalid credentials, a missing job, capacity throttling and an ambiguous server failure. Verify the consumer reports terminal errors as such and uses a bounded retry schedule for transient failures. An ambiguous submit keeps its original idempotency key.

## Attachments and handoff

1. Deliver the same attachment ID concurrently on two accounts and verify one completed download and two post associations. Verify a failed transfer remains retryable. Download Photo:42 and Document:42 independently. Accept previous scoped IDs. If the consumer downloads attachments, verify binary bytes, metadata with null values, and a filename with path separators. Simulate a truncated response, a retryable failure and a permanently unavailable attachment. Verify malformed paths and redirects to a different origin never receive the API credential.
2. Confirm the two credentials are used in their own directions and never appear in logs or example configuration. Provide setup instructions for the API origin, network access, callback URLs and subscription scope. Identify which offline tests passed and any live checks requiring operator configuration.
