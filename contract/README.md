# Message consumer handover

Copy this entire `contract/` folder into the consumer project. It contains the HTTP integration contract, schemas and synthetic fixtures for implementing real-time updates and historical backfill. The consumer can use its existing language, framework, database and configuration conventions.

## Prompt for the consumer's coding agent

```text
Read the copied contract/ directory, starting with contract/README.md and contract/HTTP.md. Implement the messaging integration in this repository using its existing architecture.

Add authenticated live and backfill POST handlers that share durable deduplication and current-state reconciliation. Add a client for submitting and tracking backfills, and for downloading attachments when the application needs their bytes. Support text, captions, attachment metadata, service actions and unfamiliar payloads.

Use the included schemas and fixtures to build offline integration tests that cover the acceptance checklist. Use synthetic values in tests and keep real credentials in the project's secret configuration. Report which values the operator must supply for a live connection.
```

## Operator inputs

Supply these when bringing up the integration. The agent can develop and test with synthetic values first.

| Input | Purpose |
| --- | --- |
| API origin and reachable network path | The consumer uses this origin to submit and poll backfills and fetch attachments. |
| Live and backfill callback URLs | The aggregator sends HTTP POST requests to these routes on the consumer. Agree on the two paths with the operator. |
| API bearer credential | The consumer sends it to the aggregator's API. |
| Callback bearer credential | The consumer verifies it on both inbound callback routes. |
| Granted account/source pairs | The operator supplies the exact `account_id` and `source_id` strings allowed for backfill. |

## Files to use

| File | Use |
| --- | --- |
| [HTTP.md](HTTP.md) | Wire contract, message content, reconciliation, backfill and attachments. |
| [ACCEPTANCE.md](ACCEPTANCE.md) | Implementation checklist and offline test scenarios. |
| [topology.json](topology.json) | Machine-readable directions, endpoints and version. |
| [event.schema.json](event.schema.json) and [backfill.schema.json](backfill.schema.json) | JSON Schema definitions for callbacks and backfill request bodies. |
| [example-event.json](example-event.json) and [message-examples.json](message-examples.json) | Complete synthetic callbacks for common and unfamiliar content. |
| [reconciliation.json](reconciliation.json) | Delivery sequences and expected projection winners. |
