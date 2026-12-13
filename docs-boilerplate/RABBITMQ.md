# Existing RabbitMQ cluster and operator handoff

Ask whether messaging is needed at all. If enabled, identify every participant and ask per service whether commands/events or bounded RPC fits its work. Recommend `command_event` for durable work that can finish after the caller disconnects. Use `bounded_rpc` when a caller must obtain a result within a defined deadline. Record accepted modes in the typed selections. A remote participant is a contract peer, not an additional product backend.

## Produce the operator request

In product `docs/RABBITMQ.md` fill out the following handoff with actual selected names. The cluster is already live. Give the operator a complete least-privilege request for existing infrastructure. No installation of a cluster or collection of administrator credentials is part of the product lifecycle.

| Handoff item | Information to supply |
| --- | --- |
| Connection | Existing cluster contact, TLS DNS name/port, vhost, trusted CA, applicable source network and certificate-verification policy. Obtain actual endpoint details from operator. |
| Identities | One application principal per trust boundary. State which identity each participant uses and where its protected credential file will reside. Operator provisions and delivers application credentials privately. |
| Topology | Exchange name/type/durability, queue owner/name/durability, routing keys and binding list for every flow. Specify delivery persistence, expiry, dead-letter route and consumer concurrency where applicable. |
| Permissions | For each principal supply anchored, escaped configure/write/read resource regexes for that vhost. A publisher writes its exchange; a consumer reads its queue. For queue binding include write on queue and read on exchange. Grant configure only for resources the principal declares. Account for reply/dead-letter flows and any broker topic policies. Use a match-nothing pattern for unused rights. |
| Sign-off | Specify who declares each resource and when. Operator confirms applied settings and provides application access. Product tests connectivity, permissions, routing, consumption and denial on an unrelated resource using application identities. |

Keep one versioned machine-readable topology and message contract as the source for all participants. Pin and check compatible contract versions, vendor from the reviewed definition if distributed independently, and fail clearly on unsupported versions. Provision or verify owned resources idempotently before publishers start. Treat declaration mismatches as an operator-visible migration. Preserve queued messages when changing arguments or replacing a queue.

## Delivery contract

Document envelope version, unique message ID, type, UTC timestamp, sender, correlation/causation ID and typed payload. Validate before dispatch, tolerate agreed additive fields and reject incompatible major versions. Test encode/decode round trips, unknown versions, malformed bodies, duplicates, reconnect and replay. Use aio-pika with bounded connection attempts. Refused credentials require operator action.

For commands/events use durable exchanges and consumer-owned queues, persistent messages, publisher confirms and unroutable-message detection. Acknowledge after durable effects. Save deduplication IDs across restarts. Bound retry attempts, quarantine exhausted messages with a redacted reason, and document replay ownership. Treat ordering and expiry as explicit contract decisions. Telemetry may have a shorter expiry and distinct loss policy.

For RPC bind a scoped reply route before publishing, use an unpredictable correlation ID, and bound the request, deadline, in-flight map and response size. Authorize the reply destination. On timeout discard pending waiters and handle late/duplicate replies safely. Report unknown execution outcome; retry a mutation only under the same idempotency key or after checking durable status. Test the server completing work after client timeout.
