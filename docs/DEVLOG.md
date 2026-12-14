# Development log

## 12.12.2026 13:28 MSK — Project intake

Codex inspected the repository root, the product README, the kit entry point and its mandatory development guide. `Get-ChildItem -Force -Name` and `Get-Content -Raw README.md` exited 0. The root contains Git metadata, a license, a one-heading README and the copied kit. Created this log and `docs/DECISIONS.md` for D001 and D002. No runtime has been implemented, so runtime checks are pending. The operator selects the deployment target, development SELinux mode and first acceptance scenario next.

## 12.12.2026 13:32 MSK — Deployment interview

Codex recorded the operator's acceptance and SELinux choices under D002. Read STACK.md, SELECTION.md and boilerplate.toml with Get-Content (exit 0). The target selection conflicts with the Fedora Server 44 floor. Checked the Fedora Project download page, which lists Server 45. Operator to reconcile the target and specify the architecture before profile generation. Implementation and runtime checks are pending.
## 12.12.2026 13:33 MSK — Capability selection

Codex recorded the operator-approved Fedora Linux 43 x86_64 exception under D002 and opened D003. Read the host-test execution and warning policy with `Get-Content` (exit 0). The operator's host-test choice is pending. No release profile or executable exists yet, so product validation and host tests have not run.
## 12.12.2026 13:33 MSK — HTTP interface selection

Codex recorded the host-test approval in D003 and opened D004 after reading `docs-boilerplate/NETWORK.md` with `Get-Content` (exit 0). Backfill initiation and WebSocket selection are pending. Runtime and deployment checks await implementation.

## 12.12.2026 13:34 MSK — Backfill entry points

Codex updated D004 with the operator's selection of consumer API and CLI backfill requests. The operator's WebSocket choice remains pending. This change records requirements only. Runtime checks await implementation.

## 12.12.2026 13:34 MSK — Storage selection

Codex recorded WebSockets off in D004. Read `docs-boilerplate/DATABASE.md` with `Get-Content` (exit 0) and opened D005 for storage selection. Product validation and runtime checks await implementation.

## 12.12.2026 14:07 MSK — SQLite selection

Codex recorded the operator's PostgreSQL opt-out and SQLite extension in D005 after inspecting the current decision and log with `Get-Content` (exit 0). No runtime or manifest changed. The operator's brief specifies modules, CLI and HTTP interfaces. Broker selection is the next open interface choice. Runtime verification awaits implementation.

## 12.12.2026 14:07 MSK — External integration selection

Codex recorded the broker decision in D006 and opened D007. Read the integration guide with Get-Content (exit 0). The operator selects optional external integrations next. No executable or dependency manifest changed.

## 12.12.2026 14:08 MSK — Integration choices confirmed

Codex updated D007 with operator approval to omit bot-token access and external inference. Protected diagnostic capture is the next operator choice. This documentation change requires no runtime test.

## 12.12.2026 14:09 MSK — Diagnostics and kit provenance

Codex closed D008 and recorded the copied kit digest in D009. `python -B docs-boilerplate/validate.py --fingerprint` exited 0. Product selections and validation await confirmation of the service identifier and frontend toggle. Runtime checks await implementation.

## 12.12.2026 14:10 MSK — Product profile

Codex closed D009, wrote selected.toml, generated PROFILE.md using the kit renderer, copied the standalone AGENTS.md template and appended product rules. Replaced the one-heading README and drafted architecture, development, stack, host-test and account integration guides. The fingerprint command succeeded. Both python -B docs-boilerplate/validate.py --selections docs/selected.toml and python -B docs-boilerplate/validate.py --product . exited 1 at the approved Fedora exception. Separate Python assertions verified the fingerprint, all feature keys and types, template prefix and exact profile text for the four active guards (exit 0). The operator owns the D010 ingress choice. The HTTP contract, operations inventory, uninstall procedure, dependency approvals and runtime implementation are pending.
## 12.12.2026 14:34 MSK — Loopback API

Codex closed D010, updated ARCHITECTURE.md and linked the draft HTTP.md consumer contract from README.md. The draft specifies local authorization, backfill requests, callback envelopes, timestamps and acknowledgments. Media byte delivery needs an operator decision because it changes the wire contract and storage requirements. Runtime and host checks await implementation.

## 12.12.2026 14:47 MSK — Media contract and dependency proposal

Codex recorded D011 and D012, revised HTTP.md, ARCHITECTURE.md and README.md, drafted OPERATIONS.md and UNINSTALL.md, and recorded the Python proposal in STACK.md. The local Windows interpreter reports CPython 3.14.7. The pip Linux-target wheel-only dry run with Telethon exited 1 because pyaes publishes source only. A second dry run resolved the other roots and rsa (exit 0). Used published hashes for Telethon and pyaes, excluded the Windows-only colorama marker and reviewed metadata for the target. Nothing installed. An initial local report read failed on the default Windows codec and was retried successfully with UTF-8. The kit check_product function passed against the actual profile and selected guards, independent of the previously reported stock selection rejection. Parsed all three HTTP JSON examples, checked provider-neutral terminology and counted 23 package digests. Operator approval of the proposed dependency set is pending. Runtime, cache recovery, dependency advisory review and Fedora deployment checks remain open.

## 12.12.2026 17:42 MSK — Release 0.1.0 implementation and local acceptance

Codex implemented D001 through D013 across src/messenger_read_only, the Bash CLI, deployment and host scripts, tests, the definition-only contract bundle and live product documents. D012 approval was recorded before adding dependency manifests. Built the portable pyaes wheel inside the isolated build venv with SOURCE_DATE_EPOCH=315532800 after verifying the approved source hash. Added separate hashed runtime, build, test and product locks and an offline wheelhouse. Checked all 23 exact dependency versions against PyPI metadata; none listed advisories at review time. The pyaes AES-128 known-answer test passed.

Implemented SQLite migrations before modifying their consumers. Initial recovery tests covered clean bootstrap, competing writers, rollback after invalid SQL, checksum rejection, unchanged reruns and retained registrations. Verified the second and third schema upgrades on fresh copies of the preceding schema. The backend now includes the loopback HTTP API, account supervision, typed native updates and raw service actions, account-scoped deletion matching, job cursors, durable callback retries, diagnostics-free status reporting, protected registration and lazy media cache. The release includes a systemd unit, root install/update entry points, installed host probes, config migration and manual teardown inventory.

The first loopback backfill fixture used a post created after the fixed request cutoff; the scan correctly excluded it. Corrected the fixture to use a historical post. The first Windows service-process smoke test passed its HTTP and CLI checks but timed out while cleaning up MSYS launcher children. Changed the Windows fixture to own the actual daemon process directly and retained Bash for the public status check. A scoped follow-up found no remaining matching fixture process. Both regressions have passing checks. The production target remains Linux.

Local verification used CPython 3.14.7, the pinned pytest 9.2.0 and pytest-asyncio 1.5.0 wheels. The Windows run loaded the Python implementations from the approved Linux HTTP wheels. With Git Bash on PATH, PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 and the approved test packages on PYTHONPATH, python -B -m pytest -o pythonpath= -p pytest_asyncio.plugin -q tests exited 0: 11 passed against the installed product wheel. Coverage includes the empty startup, real Bash CLI status, configuration preservation, host warning decisions, two account transports, service actions, edit/deletion scope, credentialed operator workflow with mocked login, actual loopback callbacks, restart retries, job isolation, coalesced cold media reads, failed transfer cleanup and expiry. The four public Bash files passed bash -n and git ls-files --stage confirms mode 100755. Only these four files were staged to record their executable mode. No product commit or remote deployment was made.

python -B docs-boilerplate/validate.py and python -B -m unittest discover -s docs-boilerplate/tests exited 0 (11 kit tests). The unchanged --product . invocation exited 1 at the approved Fedora 43 exception. Calling the kit's independent check_product document checks on the selected guards succeeded. Separate checks verified the kit fingerprint, local links, JSON examples and schemas, provider-neutral consumer terminology, Python docstring and parameter coverage, all 24 wheel hashes and packaged source/migration content. The final application wheel hash is c60937e51fb3707750a8083a9ee0773a56c9d3d8e220fd2fdfc5a653f25d5477.

Pending acceptance: the operator supplies a disposable Fedora 43 x86_64 host with authorized access for exact RPM review, native tests and Ruff, root/sudo install and update reruns, interruption/retirement checks and manual uninstall. A designated account and test source are needed for live upstream login, event, backfill and media checks. IDE hover/signature display has not been exercised. Host and upstream support remain unverified.

## 13.12.2026 15:50 MSK — Release commit preparation

Codex reviewed the release inventory and origin/main tracking branch at the operator's request to commit and push D013. No new design decision. git ls-files --stage confirmed all four wrappers have mode 100755. Both python -B docs-boilerplate/validate.py --selections docs/selected.toml and python -B docs-boilerplate/validate.py --product . exited 1 on the approved D002 Fedora 43 exception. Prior runtime checks and pending host acceptance remain as recorded above.

## 13.12.2026 15:57 MSK — Fedora RPM dry-run failure

Codex investigated the operator's failed RPM batch query under D014. The original diagnostic omitted stdout and stderr, leaving the specific missing package unknown. Updated scripts/lifecycle.py, the host-result regression tests and operating guides to report RPM details and use the verified bundled pip wheel. The application wheel and dependency versions are unchanged. A temporary Windows CPython 3.14 environment created with --without-pip successfully installed the four approved build tools offline and passed python -I -m pip check (exit 0). python -B -m pytest -p pytest_asyncio.plugin -q tests passed 13 tests (exit 0), git diff --check exited 0. Both kit selection and product validators still exit 1 at the approved Fedora 43 exception. Host dry-run confirmation remains with the operator on filestreamcloud.

## 13.12.2026 17:00 MSK — Strict upstream policy and release 0.1.1

The operator confirmed successful Fedora 43 dry run, readiness and empty CLI status for 0.1.0 after D014. For D015 Codex reviewed the pinned client, tested additive migration 0004 before switching consumers, isolated candidate sessions in cli.py and config.py, guarded RPCs and data-center transfers in upstream.py, deferred monitor.py event dispatch and mapped policy denials in http.py. Updated README, account, architecture, development, stack, operations, removal and consumer guides, topology, VERSION, product lock and wheel. No dependency or selection changes.

Windows CPython 3.14 offline source and installed-wheel pytest runs each passed 30 tests, including native phone helpers with simulated transport, 2FA challenge, token rejection, unauthorized sessions, rollback, mutation denial, secondary sender scope, HTTP cleanup and existing observation and operator fixtures. Offline wheel build and hash-locked install passed. Compared packaged Python and SQL bytes to source and prior migration digests to 0.1.0. Checked definition docstrings, topology version and git diff --check. Kit validation and 11 kit tests passed. Selection and product validation exited 1 at D002, the accepted Fedora 43 exception. No live account access, Fedora update, systemd rollback, uninstall or IDE rendering test. Operator verification on a disposable host remains pending, including real file routing and unread state.

## 13.12.2026 — Phase A design

Starting from 7dffc5b, reviewed the application and locked Telethon 1.46.0 dispatch, session, download and difference paths under D016. Pre-change selection and product checks both stopped at D002. Plan migration 0005 and recovery tests before changing the consuming code.

## 13.12.2026 17:50 MSK — Phase A implementation and local verification

D016 implemented in 0.1.2 on 7dffc5b. Migration 0005 and tests/test_migrations.py passed three migration tests before application changes. Added ingestion.py, guarded checkpoints, difference recovery and file-only update handling in upstream.py, replay, job isolation and photo selection in monitor.py, CLI reporting and config validation. Updated README, architecture, account, development, stack, operations, uninstall and HTTP guides, contract topology, VERSION, wheel and product hash. No dependency or deployment selection changes.

Initial tests/test_recovery.py runs exposed a teardown race, omitted nonzero-pts edits and deletions in pinned client difference processing, and duplicate IDs after binary round trips changed optional flag defaults. Wait for disconnect completion, merge original difference updates once and decode the same staged bytes on initial dispatch and replay. Synthetic tests now cover staging and handler failures, recovery of private and channel changes, preserved checkpoints, truncated differences, alert state, service posts and native photo chunk reads. tests/test_history.py covers malformed and legacy IDs and interrupted/exact pages. tests/test_read_only.py covers secondary push disposal. tests/test_service.py covers callback overtaking and cache expiration preserving pending work. tests/test_download_limits.py verifies single-file coalescing. The distinct-file quota tests intentionally fail only on the missing Phase B limits. Phase C sequencing remains deferred.

On Windows CPython 3.14, `python -B -m pytest -p pytest_asyncio.plugin -q tests --tb=short -rx` against src and the installed wheel (with `-o pythonpath=` and src removed from PYTHONPATH) each exited 0 with 54 passed and 2 expected failures. Used approved pure Python dependency paths and Git Bash. Offline wheel build via the DEVELOPMENT guide and hash-locked pip install exited 0. Verified migrated SQL 0001–0004 against the previous wheel and compared 0005 and packaged code to source. Verified definition docstrings, LF executable wrappers and modes, and git diff --check. `python -B docs-boilerplate/validate.py` and `python -B -m unittest discover -s docs-boilerplate/tests` exited 0, 11 kit tests passed. Both `--selections docs/selected.toml` and `--product .` exited 1 at the approved Fedora 43 exception again. No Windows Ruff executable, and wsl.exe --list --quiet exited 1 with usage, so the pinned Linux Ruff wheel remains untested. No IDE rendering, credentialed upstream traffic, native Fedora install, upgrade, systemd, rollback or removal verification. Operator host and authorized account evidence remain pending.

## 13.12.2026 — Phase B design

Started from 5a6ce2c. Reviewed delivery, session, storage, scan, download, configuration and integration paths and the D016 expected failures. Both pre-change selection and product checks rejected the approved Fedora 43 exception. D017 records the design. Test migration of legacy pending and settled rows before moving consumers to schema 6.

## 13.12.2026 18:07 MSK — Phase B 0.1.3 verification

Implemented D017 on 5a6ce2c. Added migration 0006 and maintenance.py for settlement, retention, storage reporting and operator controls. Updated config.example.ini and config.py, events.py and http.py for admission, retries and bounded callbacks, media.py, monitor.py, service.py and upstream.py for bounded work and checkpoint recovery, cli.py for scoped controls and authorization warnings, and scripts/lifecycle.py to stop prior writers on revision change. Updated README, architecture, operations, account, HTTP, stack, removal and development guides, topology, VERSION, product lock and release wheel. Existing additive configuration migration fills absent keys. No external dependency, profile or selection changes. Phase C remains deferred.

The populated v5 migration and rollback fixture passed before consumer changes. The first concurrent run exposed two test assumptions about arrival order. Verify path/kind mapping independent of order and set one slot for the controlled overtaking scenario. The initial operations fixture lacked an absolute Windows credential path. Set a private test path and assert specific validation errors. Both previous quota expectations now pass as required tests. New tests cover configured scan and callback peaks, saturation and checkpoint safety, migration and stop failure, operator controls, quota/idempotency, automatic and manual unblock, storage, aging, pending data and both settlement orders.

On Windows CPython 3.14 with the approved pure Python paths, Git Bash and plugin autoload disabled, `python -B -m pytest -p pytest_asyncio.plugin -q tests --tb=short -rx` and its installed-wheel variant with `-o pythonpath=` and src excluded from PYTHONPATH each exited 0 with 72 passed, no expected failures. Offline build per DEVELOPMENT and hash-locked reinstall exited 0. Verified package bytes, earlier migration bytes against 0.1.2, contract version, digest, definition docstrings, wrapper LF and executable bits, and git diff --check. `python -B docs-boilerplate/validate.py` and `python -B -m unittest discover -s docs-boilerplate/tests` exited 0, 11 kit tests passed. Selection and product checks with `--selections docs/selected.toml` and `--product .` each exited 1 at D002 before and after implementation. Only Linux Ruff is bundled and no Windows Ruff is available. IDE rendering, real account traffic, sustained production load, native Fedora lifecycle, rollback and removal checks remain unverified. Prior deployment verification applies only to its original version.

## 13.12.2026 — Phase C design

Starting at 209cea4, checked the event, delivery, retention, backfill and consumer contracts. Both pre-change selection and product validators stopped at the approved Fedora 43 exception. D018 records the additive contract and reconciliation design. Test v6 migration and rollback before switching enqueue to schema 7.

## 13.12.2026 21:31 MSK — Phase C release 0.1.4

Implemented D018 locally on 209cea4 for Fedora Linux 43 x86_64. Added migration 0007 and events.py allocation and envelope fields. Updated the definition-only contract, examples/reconcile.py, README, HTTP, architecture, development, stack, account, operations and removal guides, VERSION, release wheel and product lock. No upstream RPC, dependency, configuration or profile change. The migration preserves old callback bytes. Observation time remains distinct from a later recipient's queue time. Source counters survive delivery cleanup. The consumer handles precedence and tombstones. No third-party consumer was changed.

Five migration tests passed before switching enqueue. tests/test_reconciliation.py covers mixed versions, real loopback retry bytes, rollback, multiple destinations, changing routes, retention, restart, scoped ordering, timestamp ties and arrival permutations. Extended history, recovery and service assertions and supplied native snapshot messages in test_operations.py. On Windows CPython 3.14 with Git Bash, approved pure Python paths and plugin autoload disabled, `python -B -m pytest -p pytest_asyncio.plugin -q tests --tb=short` and the wheel variant with `-o pythonpath=` and src excluded from PYTHONPATH both exited 0, 78 passed each. The offline build and hash-locked install from DEVELOPMENT exited 0. Verified packaged source, SQL 0001–0006 against 0.1.3, lock hash, definition docstrings and LF executable wrapper modes. Used the existing local Draft 2020-12 validator for a separate read-only check without adding a project dependency. Both schema revisions accepted the eight contract fixtures, documentation example and four generated event types. The current schema rejected eight invalid metadata variants. Checked provider-neutral terminology in HTTP.md and contract JSON.

`git diff --check`, `python -B docs-boilerplate/validate.py` and `python -B -m unittest discover -s docs-boilerplate/tests` exited 0, 11 kit tests passed. Both `--selections docs/selected.toml` and `--product .` exited 1 at D002 before and after implementation. Only Linux Ruff is bundled and no Windows executable is available. IDE rendering, native Fedora lifecycle, live account verification and downstream deployment remain untested. The operator and consumer owners must coordinate state restoration and adoption. No complete upstream chronology is guaranteed for missing or tied revisions.

## 13.12.2026 — README operator quick start

On c803394 for Fedora Linux 43 x86_64, rewrote the README opening under D019. Added ordered clone, install, update, credential, account, dialog, source, consumer and subscription commands. Moved technical background below them. Updated DEVELOPMENT.md with the wrapper check and DECISIONS.md with the service ownership rationale. No application or host changes.

Git Bash `bash -n` parsed all 13 blocks. The application parser accepted 10 CLI examples using synthetic input. Local link targets existed. `python -B -m pytest -p pytest_asyncio.plugin -q tests/test_operator.py tests/test_entrypoints.py --tb=short` passed both tests. `git diff --check` and `python -B docs-boilerplate/validate.py` exited 0. Selection and product modes exited 1 at the approved D002 Fedora 43 exception. No real host installation, account login, credentials or consumer endpoints were exercised.

Adjusted D019 to clone into `./messenger-read-only` from the chosen parent directory and avoid a second directory change during registration. Rechecked all 13 Bash blocks, 10 CLI examples and local link targets successfully.

## 13.12.2026 — Account membership discovery and registration

Based on 10e30ef for Fedora Linux 43 x86_64 under D002 and D020. Added migration 0008 and a populated v7 upgrade test before wiring directory.py into cli.py, config.py, config.example.ini, monitor.py, ingestion.py and upstream.py. Added scoped search, confirmation, daemon refresh tickets and transactional grants. Filtered registration, replay, live processing, history and cold attachments. Updated discovery, operator, recovery, migration, observation, history, service, download and read-only tests. Updated the README, operations, architecture, development, stack, user session, uninstall and HTTP guides, topology version, VERSION, product lock and application wheel. The copied kit, dependency locks, selections and consumer envelope are unchanged.

Windows CPython 3.14 with Git Bash, portable locked dependencies and disabled pytest plugin autoload. Six migration tests passed first. The first interval fixture relied on a Linux absolute path and failed on Windows. Supplied a temporary absolute hash path and corrected a regular expression deprecation. Both initial release runs reported a stale contract topology version, fixed in contract/topology.json. Final `python -B -m pytest -p pytest_asyncio.plugin -q --tb=short tests` exited 0 with 84 passed. The offline wheel build in DEVELOPMENT.md and `python -m pip install --no-index --no-deps --require-hashes --target .venv/checked015 --upgrade --find-links wheelhouse -r requirements-product.lock` exited 0. Repeated the suite with `-o pythonpath=` and installed package in place of src on PYTHONPATH, 84 passed. Verified wheel Python and SQL bytes, function and class docstrings, executable modes, local README links, 16 Bash blocks with bash -n and 18 CLI examples with the parser.

`git diff --check`, `python -B docs-boilerplate/validate.py` and `python -B -m unittest discover -s docs-boilerplate/tests` exited 0, 11 kit tests passed. Validator modes `--selections docs/selected.toml` and `--product .` exited 1 before and after at D002. No Windows Ruff available. IDE rendering, live membership and departure timing, actual authorization and native Fedora lifecycle remain unverified. Verify these on an operator-approved deployment. No deployment or live upstream calls made.

## 14.12.2026 — Review recovery fixes and release 0.1.6

Based on 42ba6b2 under D021. Updated cli.py and upstream.py to transfer the same verified user's committed account and registered channel positions into a replacement session. Incomplete transfer sets the existing `last_possible_gap` marker with the session switch. The startup update loop requests differences before draining live traffic. Updated upstream.py, ingestion.py, directory.py and monitor.py to persist and report channel access gaps, suspend membership, and retry from the last safe position after verified reappearance. The primary sender removes the precise authorization export from pending and queued replay state on exit. The registry, migration ledger, callback envelope and dependency pins did not change. Updated the README, architecture, development, stack, operations and account guides and added ROADMAP.md for deferred findings. The host package review prompt now names the full review required before approval.

Added regressions for old positions versus newer login and dialog baselines, unreadable prior session, channel-private and channel-invalid differences at startup and reconnect, and export cancellation in queued, pending and requeued states. The first focused run exposed a partial-WAL side effect on an invalid fixture and response ordering in the refresh fixture. Fixed invalid-file handling and used the native account-difference wake order in the fixture. The first full run exposed an incomplete mocked client interface after adding the directory refresh callback. Updated that fixture and found Git Bash at C:/Git/bin for the wrapper check.

On Windows CPython 3.14 with Git Bash and the approved portable dependency paths, `python -B -m pytest -p no:cacheprovider -p pytest_asyncio.plugin -q -rs --tb=short tests` exited 0 with 92 passed. The same suite against the hash-verified installed wheel with `-o pythonpath=` exited 0 with 92 passed. Built the application wheel offline with SOURCE_DATE_EPOCH=315532800 and the approved build tools, updated requirements-product.lock and replaced the old release wheel in the bundle. Verified packaged Python and SQL bytes, exact third-party wheels and metadata hashes, unchanged build/runtime/test lock entries, and the Linux CPython 3.14 dependency closure without downloading packages.

`git diff --check`, kit validation and all 11 kit tests passed. The selection and product checks exited 1 at the existing approved Fedora 43 exception. Verified Git executable bits for the four wrappers. Native Fedora install, update, rollback, production RPM inventory, live Telegram recovery, Ruff and IDE rendering remain unverified here. Review the source-specific gap journal and retained `last_possible_gap` value after any real channel or account recovery. The operator owns credentialed and native-host acceptance.

## 14.12.2026 — Follow-up review roadmap

Under D022, recorded the operator's decision to defer the follow-up review for the initial low-volume deployment. Updated ROADMAP.md to cover all 12 findings without duplicating prior entries. Recorded the deployment assumptions and acceptance conditions in ROADMAP.md and DECISIONS.md. This was a documentation-only update. All 12 entries were verified, `git diff --check` and kit validation passed, and both selection and product validation stopped at the approved Fedora 43 exception. Runtime and host tests were skipped because the release is unchanged.
