# Development

The product selections live in `docs/selected.toml`. The generated profile is `docs/PROFILE.md`. The copied kit in `docs-boilerplate/` supplies the baseline and stays intact. See the [chronological log](DEVLOG.md) and [decision records](DECISIONS.md).

Run `python -B docs-boilerplate/validate.py` to check the kit. Add `--fingerprint` to inspect provenance, `--selections docs/selected.toml` to check values or `--product .` to check the generated product. The unchanged validator stops at the Fedora release exception before checking later product requirements.

## Working environment

Use CPython 3.14 and the checked-in Linux x86_64 wheelhouse on the selected Fedora host. From the checkout root, as an unprivileged developer, create an isolated environment and use the exact offline locks.

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install --no-index --only-binary=:all: --find-links wheelhouse --require-hashes -r requirements-build.lock
.venv/bin/python -m pip install --no-index --only-binary=:all: --find-links wheelhouse --require-hashes -r requirements-runtime.lock -r requirements-test.lock -r requirements-product.lock
.venv/bin/python -m pip check
.venv/bin/python -m pytest -q tests
.venv/bin/ruff check src scripts tests
```

Application source lives in src/messenger_read_only. db.py manages ordered, immutable SQL scripts. events.py owns envelopes, fan-out and backfill jobs. monitor.py owns account sessions and ingestion. http.py serves authorized requests and dispatches callbacks. media.py owns lazy downloads and cleanup. maintenance.py manages retention, storage reporting and scoped delivery controls. service.py owns process lifetime. cli.py implements operator commands. scripts/lifecycle.py and scripts/config_migration.py own deployment and configuration migration. The host probes under tests/host ship into the deployed release. The [contract directory](../contract/README.md) contains the complete consumer handover and the canonical HTTP specification.

directory.py filters verified private chats, groups and channels, coordinates daemon refreshes and registers sources. Exercise tests/test_directory.py with independent CLI and daemon connections. Test migration 0009 on populated v8 state, stale confirmation, undiscovered IDs, concurrent departure, rollback and archive coverage. Keep the real guarded GetDialogs, private update dispatch and private GetHistory paths in tests/test_recovery.py, including a user and channel sharing a raw ID. Verify refresh and source registration on an operator-approved account before relying on production timing.

Check README operator examples against the CLI parser and root wrappers when changing entry points. The README's mro shortcut exists only in the operator’s current Bash shell and invokes the installed CLI through runuser. Validate example syntax without running deployment or authorization commands on the development host.

Keep all account clients in upstream.py. With any approved Telethon upgrade review connection handshakes, task ownership, sender dispatch, keepalives, login, updates and borrowed download transports against the pinned code. Exercise tests/test_read_only.py, migration recovery and HTTP denial tests before shipping. Never broaden the allowlist solely to silence an error. Verify with an operator-approved account that monitoring, history and a cross-data-center cache miss preserve unread status and content. Check for unexpected session authorizations separately.

ingestion.py stages one account batch at a time. tests/test_recovery.py exercises the real 1.46.0 message box, sender policy, callbacks, native serialization, SQLite session saves and attachment iterator against synthetic responses. Keep sequential dispatch and rerun failure injection for staging, handler commits and restart. Review both account and channel differences, including nonzero positions in other_updates, before changing the pinned library. tests/test_history.py covers interrupted and exact-size pages and malformed sources. tests/test_service.py checks unordered retries and cache expiration with pending deliveries.

Phase B promotes both download quota checks in tests/test_download_limits.py to mandatory peak assertions. tests/test_operations.py covers retained counts and IDs, pending work, CLI confirmation and scope, admission at capacity, callback recovery and concurrent scans. tests/test_migrations.py upgrades a populated v5 ledger and tests interrupted settlement. tests/test_recovery.py exercises queue overflow using the pinned client. Test failed service stop and unchanged retries in tests/test_host_results.py. The existing additive configuration merger fills new options without replacing operator overrides.

Phase C preserves the 0.1 envelope. tests/test_reconciliation.py checks consumer projections under different arrival permutations, old reader compatibility, legacy HTTP retries, scoped counters and expiry. tests/test_history.py and tests/test_recovery.py verify sequence allocation through cursor and inbox recovery. Keep the Python comparison example in examples/reconcile.py where the test loads it directly from the checkout. Keep all handover links within the contract directory and omit upstream provider names, client-library names and implementation files from the handover. Keep the canonical HTTP specification, schemas, topology and synthetic fixtures synchronized with the actual wire behavior. Validate new samples against the previous reader schema and legacy events against the current schema before publication. Additive pre-1.0 revisions use the patch number. A breaking change requires a minor revision.

For a local development run use private absolute directories and the example INI. The two shell variables below are the absolute durable state and cache directories created under the current checkout. The CLI interpreter override points the Bash wrapper at the development venv. Run status in a second shell with the same settings.

```bash
export MESSENGER_READ_ONLY_STORAGE__STATE="$PWD/.local/state"
export MESSENGER_READ_ONLY_STORAGE__CACHE="$PWD/.local/cache"
export MESSENGER_READ_ONLY_PYTHON="$PWD/.venv/bin/python"
./messenger-read-only --config config.example.ini serve
```

In the second shell use `./messenger-read-only --config config.example.ini status`. On Linux SIGTERM and SIGINT stop the listener and cancel the supervised workers. Database work is committed before retry cursors advance.

## Documentation and editor settings

For PyCharm select the project venv, mark src as a source root and choose reStructuredText for Python docstrings. Use soft wrap only if desired. Disable hard wrapping, width-driven formatting and format-on-save. Keep Ruff E501 and W505 disabled. Shell source uses native comments for prerequisites and exit behavior. SQL files explain table ownership, constraints and transaction scope. IDE hover and signature rendering remain unverified in this environment. Review each changed interface and its callers in addition to lint diagnostics.

## Verification evidence

The deployment bootstrap uses the checked-in pip wheel with a SHA-256 check before execution. Exercise it with an empty temporary environment created using `python -m venv --without-pip` and verify the resulting environment with `python -I -m pip check`. The host-result fixtures cover missing RPM diagnostics and corrupt bootstrap bytes.

The development host runs Windows and Git Bash. Local verification used CPython 3.14, the installed portable account client and the Python implementations from the approved Linux HTTP dependency wheels. Live HTTP tests exercised actual loopback sockets. Account updates, history and media source reads used fixtures. The Fedora-native extension modules, systemd activation, root provisioning, full removal and credentialed upstream behavior require a disposable deployment host. See the [verification record](DEVLOG.md).

Build the product wheel with the approved build environment after a versioned source change. Use `python -m pip wheel --no-index --no-deps --no-build-isolation -w wheelhouse .` with SOURCE_DATE_EPOCH=315532800. Verify its contents and update requirements-product.lock with its new digest.

## Dependency review

The exact versions and SHA-256 hashes in the runtime, build and test locks are the approved baseline, including all transitive Python dependencies. Install only from the offline wheelhouse using the locks. Package metadata pins the direct runtime and build dependencies. The product lock tracks the application release and its build digest.

Before changing any dependency version, artifact hash, source or approved host RPM, inventory the complete dependency delta and sources. Review advisories, licenses, compatibility and recovery implications for the full closure. Compare the bundle to the locks, verify an offline install, and run the applicable regression and Fedora acceptance checks. For a Telethon change, review the pinned sender queue, pending state and reconnect, session SQLite schema, authorization and difference handling before accepting the new version. Record evidence and obtain explicit operator approval under D012 and D021 before adopting a changed baseline. The Fedora host receipt records the exact approved RPM set, including the runtime it supplies. A changed installed set requires that same full review before operator approval.

Deferred review findings and their acceptance conditions are tracked in the [development roadmap](ROADMAP.md).

## Source details

For D025, keep profiles.py, the HTTP route, service client registry, upstream read policy and [contract](../contract/HTTP.md#look-up-source-details) synchronized. Run `python -B -m pytest -q tests/test_read_only.py -k source_profile` to exercise all five kinds with the guarded client. Validate each value of contract/source-examples.json against contract/source.schema.json using Draft 2020-12. Live acceptance requires an authorized account, granted and ungranted consumers and comparison against visible profile settings. Verify access loss, rate limiting and absence of sensitive fields.

## Attachment identity in 0.1.9

Keep the typed identity in events.py aligned with cold fetch validation in monitor.py. Preserve the scoped ledger key for cache paths. Run tests/test_service.py and tests/test_migrations.py for shared downloads, legacy paths and index recovery.

## Source switches in 0.1.10

Review migration 0011, directory resolution, CLI status, event admission, history scheduling and HTTP dispatch together. Run tests/test_migrations.py, tests/test_operator.py and tests/test_service.py for rollback, selector and loopback coverage. Consumer rendering and spreadsheet generation require separate integration tests in the consuming application.

## Folder discovery in 0.1.11

Review migration 0012 and tests/test_migrations.py before changing the disposable folder cache. Exercise folders.py, directory.py, folder_cli.py, cli.py and upstream.py with tests/test_folders.py and the guarded client in tests/test_recovery.py. Check account isolation, dynamic categories, muted mentions, shared folders, incomplete scans, stale previews, disabled registrations, rollback and idempotence. Verify both source and installed wheel. On approved accounts compare mixed filters with the official client, change folder membership during confirmation and verify unread counters, grants and existing labels remain intact. Verify update, retry and backup restoration on disposable Fedora 43.

### Review regressions F01–F04

Run tests/test_folders.py with independent CLI and daemon connections. Check title reuse, duplicate names, missing names and ID-based renames in both modes. Exercise newly arrived members with empty, registered and partial caches. Inject authorization, policy and flood failures at each RPC and verify the unchanged ticket, supervisor state and retry delay. Delay inherited settings between healthy filters to check timeout isolation. Compare the rebuilt wheel against the source and run the full suite from both.

## Review regressions F05–F08 in 0.1.12

Review cli.py, folder_cli.py, directory.py and monitor.py with tests/test_folders.py and tests/test_history.py. Exercise missing and stale title guards, changes at commit time, declined renames, incomplete membership, retry limits and ambiguous names. Verify healthy sibling workers survive key loss at startup and during a folder read, the retry preserves the session, history retains progress and policy denials have a distinct operator state. Run the full suite from source and the installed wheel. Verify the operator workflow on two approved live accounts and test Fedora update and rollback before production.

## Folder grants in 0.1.13

Review cli.py, folder_cli.py and directory.py with tests/test_folders.py. Exercise both workflows with selected, all and unattended choices. Verify account and consumer isolation, disabled sources, idempotence, preserved labels, single-source compatibility, no new jobs, failure midway through route insertion and changes during confirmation. Check the identity retained across a failed folder list, joined emoji display and sanitized title collisions. Run the full suite from source and the installed package. Validate real grants and recipient visibility only with approved test accounts.

### F09–F12 regression checks

Run tests/test_folders.py for successive unattended attempts, rejected duplicate arguments, canonical Unicode equivalents, invisible formatting, preserved emoji and exact raw title guards. Run tests/test_service.py with a local HTTP server for missing-key failures on authorized and ungranted reads and alternate attachment copies. Verify both full suites against source and the hash-checked installed product.

### Mongolian variation selector coverage

Run tests/test_folders.py with -k mongolian to exercise U+180B, U+180C, U+180D and U+180F separately. Both ambiguous spellings must fail before prompting or granting access. For the numeric ID, verify that only the exact original title passes the guard.

## Sender regression checks for 0.1.14

Exercise tests/test_migrations.py for v12 retry and pending input, tests/test_recovery.py for native dispatch, history and replay, tests/test_read_only.py for client isolation and tests/test_reconciliation.py for legacy event keys. Validate current and previous fixtures against both schema revisions. Check partial sender groups, non-string IDs and populated deletion actors fail validation. Compare installed SQL and Python files against source.

## Service logging regression checks

Run tests/test_read_only.py with -k "service_logging or source_profile". Check legacy defaults, override validation, task isolation, all profile 503 branches, flood delay and redaction. Verify the additive INI merge preserves DEBUG on reruns. On disposable Fedora follow the [journal procedure](OPERATIONS.md#diagnose-source-lookups), check startup and callback events and restore INFO. Use only approved accounts and keep journal identifiers private.

## Profile admission regression checks

Exercise migration 0014 rollback and repeat migration with tests/test_migrations.py. Run the profile cases in tests/test_service.py and tests/test_read_only.py for pacing, shared and independent accounts, denial, restart recovery, idle expiry, both wait types and unchanged profile results. On disposable Fedora verify restart and rollback from a protected backup. Observe natural limits on approved accounts without deliberately exhausting quota.
