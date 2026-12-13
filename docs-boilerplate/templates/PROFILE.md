<!--
Template placeholder glossary (applies to this source file).
Each key below is a substitution token when enclosed in double opening/closing braces.
Values come from docs/selected.toml [values]; no token is a literal deployment name.
project_name: operator-selected human-readable product name.
deliverable: confirmed description of the product being built.
first_operation: first user operation with its observable success condition.
service_id: operator-selected lowercase ASCII service slug, at most 31 characters;
  the same value names the dedicated user/group, unit basename and deployment paths.
process_layout: confirmed process/job arrangement within the single backend deployment.
target_releases: nonempty list of explicit numbered supported RHEL, CentOS Stream or
  Fedora Server releases, rendered as comma-and-space-separated values.
selinux_mode: explicit operator choice active or disabled; never inferred.
master_fingerprint: sha256-prefixed digest calculated from the copied kit by validate.py.
broker_modes: conditional service-slug-to-mode mapping when RabbitMQ is selected;
  sorted by service slug and rendered as name=mode entries separated by comma and space.
The conditional markers below name registry guards; their bodies are included only
when the named guard is active. Markers are removed by the rendering procedure.
Omit this source glossary from the generated product profile.
-->
# {{project_name}} deployment profile

Deliverable: {{deliverable}}
First product operation: {{first_operation}}
Backend unit: `{{service_id}}.service`
Process layout: {{process_layout}}
Supported RHEL-family releases: {{target_releases}}
SELinux development policy: {{selinux_mode}}

Kit fingerprint: {{master_fingerprint}}

Install/update: root or sudo from the cloned repository root. Host helpers: root or sudo from its `scripts/` directory.
Runtime identity: `{{service_id}}:{{service_id}}`, a dedicated non-login account created at install.
The strict stack and operator approval for every dependency addition are mandatory; see `docs/STACK.md`.

Mandatory development deliverables: `docs/DEVLOG.md`, `docs/DECISIONS.md`, `docs/DEVELOPMENT.md`, `docs/UNINSTALL.md` and synchronized live product docs.
Every authored non-HTML language requires thorough standard IDE-readable in-code documentation, including all internal and cross-module interfaces and parameters; follow `docs-boilerplate/DEVELOPMENT.md`.

No line-length limits apply to coding, documentation, formatting, linting or tests. Long lines are acceptable; disable width-based rules and automatic hard wrapping.

Install and update must be idempotent. Initialize selected resources on install and complete required config and database migrations before activating dependent code on update. When retiring a managed file, append the incoming numeric release version to its complete name as in `worker.ini.removed-in-v-2-4-1.backup` for version 2.4.1. Track each remaining backup for manual removal via `docs/UNINSTALL.md`. One backend deployment owns the active virtual environment and runs its systemd service as the project account.

| Interface | Ownership |
| --- | --- |
| Local runtime | Backend service |
<!-- if listener -->
| HTTP listener | Backend aiohttp application |
<!-- end -->
<!-- if client -->
| Outbound HTTP | Backend aiohttp client session |
<!-- end -->
<!-- if sockets -->
| WebSockets | Backend listener and shutdown handler |
<!-- end -->
<!-- if storage -->
| PostgreSQL | Backend asyncpg pool and versioned SQL migrations |
<!-- end -->
<!-- if browser -->
| Browser assets | nginx revalidates every requested cached asset on each load and transfers bodies for new or changed files |
<!-- end -->
<!-- if ai -->
| Model inference | Multiple simultaneous models via backend HTTP client, each with its own provider or aggregator and credential reference |
<!-- end -->
<!-- if bot -->
| Telegram bot | Token-only HTTP Bot API |
<!-- end -->
<!-- if identity -->
| Telegram user identity | Backend-owned Telethon session with approved locked version |
<!-- end -->
<!-- if diagnostics -->
| Deep diagnostics | Protected, time-limited diagnostic output |
<!-- end -->

<!-- if webhook -->
Telegram updates enter through a protected backend webhook.
<!-- end -->
<!-- if polling -->
The backend polls Telegram for bot updates.
<!-- end -->
<!-- if public_assets -->
Publish the checked-in `frontend/public` tree.
<!-- end -->
<!-- if built_assets -->
Publish the generated `frontend/dist` tree.
<!-- end -->
<!-- if public_ui -->
The browser site serves public content.
<!-- end -->
<!-- if session -->
Browser sessions are issued and verified by the backend.
<!-- end -->
<!-- if broker -->

## Broker handoff

Service messaging choices: {{broker_modes}}
<!-- end -->
<!-- if commands -->
Durable commands and events use correlated, idempotent delivery.
<!-- end -->
<!-- if rpc -->
Bounded RPC uses a reply route, correlation identifier and caller deadline.
<!-- end -->

<!-- if host_checks -->
## Host test package

Run the selected product-specific host test package on EVERY install and update, including unchanged reruns. Display PASSED green, FAILED red and WARNING yellow; prompt the operator in the CLI for each warning decision. See `docs/HOST-TESTS.md`.
<!-- end -->
