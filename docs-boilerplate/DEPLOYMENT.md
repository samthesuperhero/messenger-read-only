# Deployment inventory and secret names

## Placeholder definitions

**`<service>` means the operator-selected project service identifier (`values.service_id`), used as the dedicated user, group, systemd unit basename and deployment path component.** For example, `order-worker` produces `order-worker:order-worker`, `order-worker.service` and `/etc/order-worker/`.

Angle brackets denote placeholders, never literal directory/file names. Expand them in product `docs/OPERATIONS.md` and executable commands before deployment. Quote expanded paths in shell commands. Repository-relative paths in other guides are relative to `<checkout>` unless stated otherwise; this inventory uses full paths explicitly.

| Placeholder | Exact meaning and source |
| --- | --- |
| `{{field}}` | Generic explanatory notation: replace `field` with a registry key and substitute its typed selected value. It is not a deployment path or a literal field named `field`; the real profile keys are defined at the top of templates/PROFILE.md. |
| `X-Y-Z` in a retirement filename | Incoming VERSION's numeric major, minor and patch separated by hyphens, e.g. `2-4-1`. |
| `<checkout>` | Absolute physical path to the cloned **product repository on the deployment host**, containing root `install` and `update` scripts and `scripts/`. Chosen by the operator when cloning, e.g. `/srv/checkouts/order-worker`. It is neither the original docs-boilerplate clone on the dev machine nor the deployed `/opt/<service>/current` release. Validate its owner and working directory under the lifecycle contract. |
| `<service>` | Operator-selected `values.service_id`, used consistently for user, group, unit and path names. Lowercase ASCII slug, at most 31 characters, validated against the host's naming rules; e.g. `order-worker`. |
| `<revision>` | Full immutable product Git commit ID whose artifacts are being deployed, obtained from the verified checkout. Never a shortened hash, branch name or kit fingerprint. |
| `<run>` | Unique filesystem-safe lifecycle run identifier allocated by the root lifecycle process and stored in its journal, e.g. UTC timestamp plus random suffix. Reuse that identifier when resuming the same pending run; a new run receives a new ID. No slashes or traversal components. |
| `<helper>` | Actual filename of a developed public host helper in `<checkout>/scripts/`, e.g. `host-check`. Enumerate each name and arguments in product operations docs; not an arbitrary user-supplied command. |
| `<purpose>` | Stable lowercase kebab-case credential purpose selected by the developer and approved in the product secret inventory, e.g. `postgres-runtime-password`. It contains no credential value or path separator. |
| `<provider>` | Stable lowercase kebab-case label for the specific approved external trust provider, e.g. `postgres-primary`. Used to distinguish CA files; not a URL, hostname-derived path or credential. |
| `<check-id>` | Stable identifier assigned to one host test in the product test manifest, used in CLI output and warning prompts; never executed as a command. |
| `<staged-main.conf>` | Absolute path to the complete candidate nginx main configuration, normally `/var/lib/<service>-lifecycle/staging/<run>/nginx.conf`. Used by `nginx -t -c`; that file must reproduce live include-prefix semantics while selecting the candidate site. |

`venv/` in a release means `/opt/<service>/releases/<revision>/venv/`. `current` is a root-managed symlink, not a placeholder. `*.secret`, `*-key.pem` and similar names in ignore rules are glob patterns, not deploy filenames. SQLite session sidecars mean `telegram-user.session-journal`, `telegram-user.session-wal` and `telegram-user.session-shm` when SQLite creates them. The `{{field}}` syntax in the profile template refers to typed registry fields and is expanded by the rules in [SELECTION.md](SELECTION.md).

## Always mandatory: paths and deployment actions

Every product MUST implement this base table. Create persistent base directories during install; create per-run backup/staging children only when the run needs them. Verify/reconcile on update, preserving existing data and identity. Expand the inventory with actual paths, creation phase, owner/group, mode, backup/retention and removal policy. Add SELinux contexts only when the operator selected active mode; omit them entirely for disabled mode. System parent directories and vendor package files remain vendor-owned; record RPM manifests rather than claiming ownership.

| Path/resource | Owner and mode | Required deployment action |
| --- | --- | --- |
| `<checkout>/install`, `<checkout>/update` | Checkout owner; executable 0755, Git 100755 | Reviewed root-level entry points; invoke from checkout root as root/sudo. Never used as service working directory. |
| `<checkout>/scripts/`, `<checkout>/config.example.ini`, `<checkout>/migrations/config/`, `<checkout>/deploy/`, `<checkout>/requirements-runtime.lock`, `<checkout>/requirements-build.lock`, `<checkout>/requirements-test.lock` | Checkout owner; dirs 0755, files 0644 | Develop lifecycle implementations, secret-free examples, versioned config migrations, unit templates and approved dependency locks. Use these canonical lock filenames in the generated product; lock the approved development test tools even when the optional on-host package is disabled. |
| `<service>` user/group | System account, no login/sudo | Install creates and records ownership; reruns verify and preserve UID/GID. |
| `/opt/<service>/`, `/opt/<service>/releases/` | root:root 0755 | Immutable release parent; service cannot write. |
| `/opt/<service>/releases/<revision>/` | root:root dirs 0755; data/code 0644, executables 0755 | Installed package, `venv/`, approved dependency inventory, revision metadata; stage before activation. One active venv; inactive previous/candidate venvs exist only for safe activation/recovery. |
| `/opt/<service>/current` | root-managed symlink | Atomic link to validated release; runtime paths use it. Retain previous release until health and retention policy allow removal. |
| `/etc/<service>/` | root:<service> 0750 | Root-managed runtime configuration. |
| `/etc/<service>/config.ini` | root:<service> 0640 | Nonsecret typed settings and absolute credential-file references. Migration preserves local intent. |
| `/var/lib/<service>/` | `<service>:<service>` 0750 | Durable application state, explicit per-feature subdirectories and retention; never emptied by install/update. |
| `/run/<service>/` | `<service>:<service>` 0750 | Unit `RuntimeDirectory` creates it on start; ephemeral sockets/PIDs must be individually listed. |
| `/var/lib/<service>-lifecycle/` | root:root 0700 | Journal/metadata kept separate from service-writable state. |
| `/var/lib/<service>-lifecycle/manifest.json` | root:root 0600 | Install records actual deployed paths and ownership. Promote the target manifest on successful update. Keep an inventory of surviving retired files, including both sibling and protected backups, for recovery and manual uninstall. |
| `/var/lib/<service>-lifecycle/state.json` | root:root 0600 | Pending/completed phases, revision and hashes, owed restarts; no credential values. |
| `/var/lib/<service>-lifecycle/backups/<run>/` | root:root dirs 0700, files 0600 | Byte-exact config backups and manifest recording original owner/mode (plus context only in active SELinux mode). Inventory retired files with the suffix `.removed-in-v-X-Y-Z.backup`, their original paths and recovery metadata per [lifecycle](LIFECYCLE.md). Secret-bearing backups are segregated here with explicit retention; no ordinary backup export. |
| `/var/lib/<service>-lifecycle/staging/<run>/` | root:root 0700 | Validated candidates (plus nginx staging tree when selected); cleanup only completed/abandoned runs with no recovery dependency. Final replacement candidates are on the target file's filesystem. |
| `/run/lock/<service>-lifecycle.lock` | root:root 0600 | Shared install/update/mutating-helper lock; parent is trusted root-owned directory. No secrets. |
| `/etc/systemd/system/<service>.service` | root:root 0644 | `User=<service>`, `Group=<service>`, absolute venv executable, working directory under `/opt/<service>/current`, config check, bounded stop/restart and least privilege. Extra units/drop-ins must be explicitly listed. |
| journald (vendor-managed storage) | Vendor defaults and access policy | Structured stdout/stderr logs; no product logfile by default. Configure explicit limits if product owns a drop-in, and add its exact path to inventory. |

## Optional: only for the selected option

Create shared resources once if any selected option needs them. Omit resources used exclusively by unselected options. Once selected, its listed actions become mandatory and share the lifecycle idempotency, migration and recovery contracts. Record every additional output explicitly; do not create undeclared optional resources. Select implementation options (cache, helpers, private CA, TLS ownership, tmpfiles, firewall exposure) in the product decision log when relevant; registry feature flags remain the authority for registered capabilities.

### Runtime secrets: any selected feature needing credentials

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/etc/<service>/secrets/`, `/etc/<service>/secrets/<purpose>.secret` | root:<service> directory 0750, files 0640 | Create only needed runtime credentials; preserve existing bytes on rerun. PostgreSQL: `postgres-runtime-password.secret`; messaging: `rabbitmq-password.secret`; bot: `telegram-bot-token.secret`; Telegram identity: `telegram-api-hash.secret`; inference: one credential file per configured local model and purpose, e.g. `inference-draft-api-key.secret` and `inference-review-api-key.secret`; browser sessions: `session-signing-key.secret`, when the chosen auth design uses it. Enumerate any additional required credential. |

### PostgreSQL (`features.postgres`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `<checkout>/migrations/sql/` | Checkout owner; directory 0755, SQL files 0644 | Ship ordered immutable migration files and version checksums. |
| `/etc/<service>/provisioning/`, `/etc/<service>/provisioning/postgres-migration-password.secret` | root:root directory 0700, file 0600 | Provision separate migration credentials when password authentication is used; never expose them to runtime. If another authentication method is selected, document its exact protected resources instead. |
| Application schema, migration ledger, sequences, tables, grants and seed data | Declared migration/runtime DB principals | Initialize once on install, migrate before dependent code activation on update; preserve data and verify runtime permissions. Cluster/database/roles remain verified operator handoffs unless separately approved. |

### Messaging (`features.rabbitmq`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| Broker exchanges, queues and bindings | Approved application principal and topology owner | Verify operator-provisioned cluster/account, reconcile only owned topology, preserve queued messages. Inventory exact resource names and permissions. |

### Browser assets (`features.frontend`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/var/www/<service>/`, `/var/www/<service>/releases/`, `/var/www/<service>/releases/<revision>/` | root:root directories 0755, asset files 0644 | Publish public assets with per-file validators stable for unchanged content. Verify conditional GETs through nginx after release switches. Apply SELinux labels only in active mode. |
| `/var/www/<service>/current` | root-managed symlink | Atomically select the verified asset release; retain assets needed by existing clients and recovery. |

### nginx reverse proxy / HTTPS (browser frontend or approved API proxy)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/etc/nginx/conf.d/<service>.conf` | root:root 0644 | Migrate the live project site, preserve unrelated sites, validate full staged/live config and reload only when needed. List owned includes individually. |
| `/var/lib/<service>-lifecycle/staging/<run>/nginx.conf` | root:root 0600 under 0700 staging directory | Create complete test configuration with correct include semantics before activation. |
| `/etc/<service>/tls/`, `/etc/<service>/tls/server-fullchain.pem`, `/etc/<service>/tls/server-key.pem` | root:root directory 0700; full chain 0644, private key 0600 | Only when the product owns TLS files; provision and validate before nginx activation. Otherwise record actual external certificate-manager paths and ownership, without taking them over. |

### Private CA trust (any selected external integration)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/etc/<service>/ca/`, `/etc/<service>/ca/<provider>-ca.pem` | root:<service> directory 0750, files 0640 | Install approved public CA certificates and migrate trust references. Never store private keys here. |

### Telegram user identity (`features.telegram_user`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/var/lib/<service>/sessions/`, `/var/lib/<service>/sessions/telegram-user.session` and SQLite sidecars defined above | `<service>:<service>` directory 0700, files 0600 | Authorize once interactively, preserve session state on rerun, allow runtime writes and exclude from ordinary backups/logs. |

### Deep diagnostics (`features.deep_diagnostics`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/var/lib/<service>/diagnostics/` | `<service>:<service>` directory 0700, captures 0600 | Capture disabled by default; redact, bound size/expiry, enforce retention. |

### Host test package (`features.host_tests`)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `<checkout>/tests/host/`, installed `/opt/<service>/releases/<revision>/host-tests/` | Checkout owner in source, root:root in release; directories 0755, files 0644 | Develop and deploy the approved test package with the candidate release. Execute its preflight/smoke phases on every install/update under the identities each probe needs. |
| `<checkout>/scripts/host-check` | Checkout owner, 0755 / Git 100755 | Public rerun entry point; root/sudo from `scripts/`, same checks and warning decision contract as lifecycle. |
| `/var/lib/<service>-lifecycle/reports/`, `/var/lib/<service>-lifecycle/reports/<run>.json` | root:root directory 0700, reports 0600 | Store sanitized check results, operator warning decisions, actual deployment state and exit status with bounded retention. |

### Other approved host helpers

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `<checkout>/scripts/<helper>` | Checkout owner, 0755 / Git 100755 | Develop only relevant helpers; enumerate each name. Enforce root/sudo and `scripts/` working directory; mutating helpers share the lifecycle lock. |

### Cache and extra ephemeral paths

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| `/var/cache/<service>/` | `<service>:<service>` 0750 | Create only if the implementation needs a cache; define limits and safe eviction. |
| `/etc/tmpfiles.d/<service>.conf` | root:root 0644 | Only for approved ephemeral paths not managed by unit `RuntimeDirectory`; enumerate every path and avoid duplicate ownership. |

### SELinux support (`values.selinux_mode = "active"` only)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| Declared SELinux file contexts, booleans and any approved local policy artifacts | Root-managed host policy | Develop, install and verify only required scoped rules, inventory exact artifacts/paths and preserve enforcement. Omit this entire option and SELinux development/testing for `disabled`; never disable SELinux from lifecycle tooling. |

### Firewall exposure (selected network interfaces needing host rules)

| Path/resource | Owner and mode | Deployment action |
| --- | --- | --- |
| Declared firewalld rules, ports, zones and optional service definitions | Root-managed host policy | Record exact rules and any definition-file paths, reconcile only owned rules and preserve unrelated policy. This option is independent of SELinux mode. |

Write and maintain a corresponding manual removal step and absence check in product `docs/UNINSTALL.md` for every owned inventory entry, including backups from earlier releases and options. Follow the [uninstall guide](UNINSTALL.md).

## Secret file contract

Names are stable lowercase kebab-case purposes with `.secret` for a single opaque text value, `.pem` for PEM certificates/keys, and `.session` for the selected Telegram session format. Do not include usernames, credential contents, dates or rotation versions in the stable filename. Use separate `*-runtime-*` and `*-migration-*` credentials when privileges differ. Document content encoding, newline handling and reader for each secret; do not blindly trim arbitrary credential bytes. Private PEM keys end in `-key.pem`; public CA files end in `-ca.pem`.

Secrets MUST be outside Git and ordinary config, arguments, logs, environment dumps, frontend files and world-readable temporary paths. Generated product `.gitignore` must cover `*.secret`, `*.session`, session sidecars, `*-key.pem` and local secret directories. Ignore rules are not a substitute for pre-commit/review checks. Preserve existing secret bytes on repeated install/update. Create with restrictive permissions before writing, validate references without echoing values, replace atomically on explicit rotation, and reload only affected readers. Use a root-only backup policy for secret migrations. Runtime-writable credentials such as session databases use the explicitly listed state path, never a writable `/etc` directory.
