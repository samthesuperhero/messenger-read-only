# messenger-read-only

A single Python service monitors messages through multiple authorized user accounts and delivers creations, edits and observed deletions to subscribed consumers over HTTP. It starts with zero accounts, sources and consumers. Historical scans can be started through the local consumer API or the operator CLI. Attachments download on first access. The default cache retention is 60 idle days.

The upstream client denies unapproved requests, including read receipts, reactions, membership changes and content writes. Only the interactive CLI can log in a user. An authorized attachment download may extend the existing session to the file’s data center.

Release 0.1.4 stages monitored updates in SQLite before dispatch and requests missed changes after verified reconnects. Check `status` for `ingestion_failed`, `pending_updates` and `last_possible_gap`. See [recovery and upgrade guidance](docs/OPERATIONS.md) before applying migration 0007. Backfill can recover accessible snapshots but cannot reconstruct all missed edits or deletions.

The service keeps retrying failed callbacks. Inspect blocked work with `delivery-list reader` for the example consumer. Acknowledged payloads expire after 7 days, terminal jobs after 30 days and settled event IDs after at least 90 days by default. Pending work never expires automatically. See [operational controls](docs/OPERATIONS.md) for safe retry, explicit abandonment and configurable resource limits.

Consumer developers can start with the [HTTP contract](docs/HTTP.md) and [machine-readable definitions](contract/topology.json). Operators can inspect the [deployment inventory](docs/OPERATIONS.md), [account setup](docs/TELEGRAM-USER.md) and [manual removal procedure](docs/UNINSTALL.md).

New live and backfill events include a per-account, per-source observation sequence and message timestamps. The 0.1 envelope stays compatible with pending deliveries from older releases. Use the [consumer merge rules](docs/HTTP.md#reconcile-a-post) and [tested Python example](examples/reconcile.py) to prevent late snapshots and retries from undoing edits or resurrecting deleted posts.

## First operation

The deployment target is Fedora Linux 43 x86_64 with CPython 3.14 and disabled SELinux, as accepted in the [decision record](docs/DECISIONS.md). The repository includes hash-locked wheels for offline application installation. The install and update scripts operate on a reviewed, clean product checkout. Commit the project files and preserve the executable modes when preparing that checkout. These commands are for a disposable host first. The Windows development environment has verified the application operation and simulated integrations. A full Fedora lifecycle run is still pending.

Run from the product checkout root on the deployment host:

```bash
sudo ./install --dry-run --verbose
sudo ./install
sudo -u messenger-read-only /opt/messenger-read-only/current/bin/messenger-read-only status
```

The installer verifies the bundled pip wheel and uses it to initialize the release environment offline. If the RPM check fails, the dry run prints the package manager diagnostic and a read-only command to repeat the query.

The initial status has `account_count` and `subscription_count` equal to zero. The backend binds to 127.0.0.1 on port 8765 by default. A local read of `GET /ready` returns HTTP 200 and `{"status":"ready"}`. No application credentials are needed for this operation.

## Register an account and route a source

The following examples use literal local account and consumer labels `primary` and `reader`. The variable `source_id` is the signed decimal ID of a conversation accessible to primary. Obtain it from the dialog listing. The example callback ports and paths represent endpoints served by reader. Configure them to match the consumer deployment.

1. Set the application ID and provision the protected application hash as described in [account setup](docs/TELEGRAM-USER.md).
2. Run the Bash CLI as the runtime user. Register the account interactively. For dialog discovery or reauthorization of an existing session, stop the service briefly so the CLI can own that session. Enter a phone number starting with `+` and 7–15 digits. For an existing label use `account-add primary --reauthorize` with the same human identity.

```bash
cli=/opt/messenger-read-only/current/bin/messenger-read-only
sudo -u messenger-read-only "$cli" account-add primary
sudo systemctl stop messenger-read-only.service
sudo -u messenger-read-only "$cli" account-dialogs primary
sudo systemctl start messenger-read-only.service
read -rp 'Signed source ID from account-dialogs: ' source_id
sudo -u messenger-read-only "$cli" source-add primary "$source_id" "Monitored source"
```

3. Provision separate API and callback credential files for the consumer. The [operations guide](docs/OPERATIONS.md) gives commands and permissions. Register the destination and grant it this account/source pair.

```bash
sudo -u messenger-read-only "$cli" consumer-set reader --live http://127.0.0.1:9090/live --history http://127.0.0.1:9090/backfill --api-token-file /etc/messenger-read-only/secrets/reader/api.secret --callback-token-file /etc/messenger-read-only/secrets/reader/callback.secret
sudo -u messenger-read-only "$cli" subscribe reader primary "$source_id"
sudo -u messenger-read-only "$cli" backfill reader primary "$source_id" 7 --key initial-week
sudo -u messenger-read-only "$cli" status
```

Each additional account has its own registration and sources. The status report includes accounts, source labels, per-consumer routes, job acknowledgments, pending deliveries and classified delivery errors. Deletion delivery requires an observed update attributable to a monitored source. Backfill reads the history still available upstream.

## Update and verify

Run `sudo ./update` from the checkout root with a configured Git upstream. Install and update run preflight and smoke checks. To repeat the host checks from the checkout, run:

```bash
cd scripts
sudo ./host-check
```

The [development guide](docs/DEVELOPMENT.md) includes the local test commands and verification limits. The kit validator rejects Fedora 43 under its built-in Fedora 44 floor. The [profile](docs/PROFILE.md) records the operator-approved exception.
