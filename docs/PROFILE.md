# messenger-read-only deployment profile

Deliverable: Read-only multi-account messaging aggregator with a Bash-wrapped CLI, live HTTP delivery and resumable backfill.
First product operation: Start with zero accounts and zero subscriptions, verify HTTP readiness, and confirm both zero counts through the Bash CLI.
Backend unit: `messenger-read-only.service`
Process layout: One asyncio backend process in one systemd unit, with HTTP and monitoring modules.
Supported RHEL-family releases: Fedora Linux 43
SELinux development policy: disabled

Kit fingerprint: sha256:d2135dea0be967e8c8b0930b3f98ed1aed466e6a13e0593a7cab4393a671bfd8

Install/update: root or sudo from the cloned repository root. Host helpers: root or sudo from its `scripts/` directory.
Runtime identity: `messenger-read-only:messenger-read-only`, a dedicated non-login account created at install.
The strict stack and operator approval for every dependency addition are mandatory; see `docs/STACK.md`.

Mandatory development deliverables: `docs/DEVLOG.md`, `docs/DECISIONS.md`, `docs/DEVELOPMENT.md`, `docs/UNINSTALL.md` and synchronized live product docs.
Every authored non-HTML language requires thorough standard IDE-readable in-code documentation, including all internal and cross-module interfaces and parameters; follow `docs-boilerplate/DEVELOPMENT.md`.

No line-length limits apply to coding, documentation, formatting, linting or tests. Long lines are acceptable; disable width-based rules and automatic hard wrapping.

Install and update must be idempotent. Initialize selected resources on install and complete required config and database migrations before activating dependent code on update. When retiring a managed file, append the incoming numeric release version to its complete name as in `worker.ini.removed-in-v-2-4-1.backup` for version 2.4.1. Track each remaining backup for manual removal via `docs/UNINSTALL.md`. One backend deployment owns the active virtual environment and runs its systemd service as the project account.

| Interface | Ownership |
| --- | --- |
| Local runtime | Backend service |
| HTTP listener | Backend aiohttp application |
| Outbound HTTP | Backend aiohttp client session |
| Telegram user identity | Backend-owned Telethon session with approved locked version |


## Host test package

Run the selected product-specific host test package on EVERY install and update, including unchanged reruns. Display PASSED green, FAILED red and WARNING yellow; prompt the operator in the CLI for each warning decision. See `docs/HOST-TESTS.md`.
