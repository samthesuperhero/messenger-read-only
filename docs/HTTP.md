# Consumer HTTP contract

Copy the entire [consumer handover folder](../contract/README.md) into the consumer project. It contains the full [HTTP specification](../contract/HTTP.md), schemas, fixtures and the prompt for a consumer coding agent.

## Reconcile a post

See the [reconciliation rules and worked example](../contract/HTTP.md#reconcile-a-post). This repository also has a [tested comparison reference](../examples/reconcile.py).

## Source lookup in 0.1.8

See the [authenticated account and source lookup](../contract/HTTP.md#look-up-source-details) and [five response examples](../contract/source-examples.json). The callback envelope stays at 0.1.

## Attachment identity in 0.1.9

See the [download contract](../contract/HTTP.md#download-an-attachment). New descriptors use one typed object ID across accounts. Old scoped URLs still require their original route.

## Source visibility in 0.1.10

Use [GET /v1/sources](../contract/HTTP.md#list-visible-sources) for consumer UI and XLSX filtering. The callback envelope stays at 0.1.

## Temporary session key loss in 0.1.13

Source details return HTTP 503 with source_temporarily_unavailable when the upstream session key is temporarily unavailable. Before streaming an attachment, try any other currently authorized copies after key loss. If none can serve it, return HTTP 503 with attachment_temporarily_unavailable. Both use the existing JSON error envelope. Ungranted references remain opaque. See the [consumer HTTP contract](../contract/HTTP.md).

## Sender fields in 0.1.14

Live and historical callback bodies now carry [sender attribution](../contract/HTTP.md#sender-attribution) in envelope 0.1. Older deliveries retain their original bodies. No new endpoint or credentials are needed.

## Troubleshooting source details

The consumer still receives HTTP 503 with code `source_temporarily_unavailable` for missing or replaced clients and temporary upstream failures. Operators can [trace the lookup in the service journal](OPERATIONS.md#diagnose-source-lookups). Consumers need no changes.

## Profile retry timing in 0.1.16

See the [source lookup contract](../contract/HTTP.md#look-up-source-details). Authorized requests triggering or encountering an account cooldown return 503 with Retry-After in whole seconds. A queue timeout also includes a retry delay. Other temporary failures may omit the header. No error code or JSON schema changes.
