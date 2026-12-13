# Project instructions for coding agents

## Start and resume work

- Work through the init stages in `docs-boilerplate/README.md`. At the start of each task, read the product README, relevant live documents, `docs/selected.toml`, the latest development log entries and applicable decisions as they become available. Consult the relevant kit guides during design, implementation, review and deployment.
- Ask the operator for the service identifier, target releases, SELinux policy and optional features. Obtain explicit answers before relying on a choice. Record open questions and who can resolve them. Keep the copied kit intact. Review kit upgrades deliberately, reconcile product selections and instructions, and update the fingerprint and decision record.

## Deliver development records with every change

- Maintain `docs/DEVLOG.md`, `docs/DECISIONS.md` and `docs/DEVELOPMENT.md` from initialization onward. Record decisions and their rationale, actions taken, affected files, checks and actual results, failures, skipped checks and unresolved work before each handoff. Keep secrets out of records.
- Keep the product README, architecture, operations, stack, selected values, generated profile and enabled interface docs synchronized with code and tests. Distinguish planned work from verified behavior. Follow `docs-boilerplate/DEVELOPMENT.md` for the full record and review requirements.

## Document and check the source

- Thoroughly document every developer-facing construct in every authored language except HTML, including internal objects, functions, classes, methods, parameters, fields, fixtures, scripts and migrations. Use standard IDE-readable docstrings or native documentation comments at the definition. Explain cross-module contracts, inputs, outputs, units, side effects and failure behavior. Embedded JavaScript and CSS follow their own language rules.
- Define every substitution placeholder at the top of each file that uses it. Give its source, meaning, constraints and substitution rules.
- Long lines are acceptable. Never impose a line-length limit in coding, documentation, review, formatting, linting, CI or tests. Disable width-based warnings and automatic hard wrapping, including Ruff E501/W505 and width-driven format gates.

## Follow the approved deployment contract

- Follow the strict stack in `docs-boilerplate/STACK.md` and the product's approved exact dependency locks. The stack defines version minimums without ceilings. Obtain explicit operator approval before adding or changing runtime, transitive, build, test, frontend or host dependencies. Record the approved versions and sources.
- Target the selected RHEL, current CentOS Stream or Fedora Server releases. For an active SELinux policy, implement and test scoped access under enforcement. For a disabled policy, assume disabled hosts and omit SELinux integration. Lifecycle scripts must never disable SELinux.
- Require root or sudo from the product clone root for install/update and from its `scripts/` directory for public host helpers. Create the dedicated project user and group during install. Run product systemd services under that identity.
- Implement idempotent install and update following `docs-boilerplate/LIFECYCLE.md`. Design migrations and recovery tests before changing consumers. Initialize all selected product resources on install. Stage and validate every owned configuration, including the live nginx site when selected. Quiesce affected writers before incompatible changes. Apply required PostgreSQL migrations before activating dependent code. Preserve operator settings, secrets and durable state across retries.
- When the frontend is selected, apply the browser and nginx rules in `docs-boilerplate/FRONTEND.md`: revalidate each requested cached asset on every load, including hashed files, and reuse unchanged bodies. When inference is selected, configure concurrent model IDs with explicit endpoints and per-model credential references as specified in `docs-boilerplate/INTEGRATIONS.md`.
- During update, preserve removed project files with their full original filename plus the incoming version suffix (for 2.4.1 append `.removed-in-v-2-4-1.backup`) specified in `docs-boilerplate/LIFECYCLE.md`. Verify recovery on retries and rollback.
- Create and maintain `docs/UNINSTALL.md` with a complete sequence of shell commands root can run manually, one by one, to remove all project-owned deployment artifacts. Follow `docs-boilerplate/UNINSTALL.md`, reconcile every inventory change and verify absence on a disposable host.
- Expand the mandatory and selected optional tables in `docs-boilerplate/DEPLOYMENT.md` into the product operations guide with actual paths, owners, permissions, deployment actions and secret filenames. Use the documented naming and access rules for secrets.
- Run baseline checks on every install and update. If the operator selects a dedicated host test package, run its preflight and smoke phases on every actual install/update, including unchanged reruns. Report green PASSED, red FAILED and yellow WARNING with text labels. Failures block progress. Prompt in the CLI for each actionable warning and record the operator's continue, retry or abort decision. Missing input defaults to abort.

## Verify before handoff

Run the kit's selection and product validation and the applicable checks in `docs-boilerplate/ACCEPTANCE.md`. Review documentation coverage, IDE readability and actual host evidence. Report outstanding verification accurately. A task is complete when its implementation, tests, decisions, log and current product docs agree.

## Project decisions

Use the approved Fedora Linux 43 x86_64 and SQLite exceptions in docs/DECISIONS.md. Keep consumer contracts provider-neutral. Format application dates and times in Europe/Moscow using DD.MM.YYYY and 24-hour time.
