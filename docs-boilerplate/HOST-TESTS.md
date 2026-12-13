# Optional product-specific host test package

## Placeholders used in this file

All placeholders are symbolic: substitute validated product values before executing commands, and quote expanded shell paths.

| Placeholder | Definition |
| --- | --- |
| `<check-id>` | Stable identifier of a specific check in the product host-test manifest. Used in reports and warning prompts, never executed as a command. |
| `<checkout>` | Absolute physical path to the cloned product repository on the deployment host, containing install, update and scripts/; chosen by the operator, e.g. /srv/checkouts/order-worker. Not the dev-machine boilerplate clone or installed release. |
| `<run>` | Unique filesystem-safe run ID generated and journaled by lifecycle tooling (e.g. UTC timestamp plus random suffix). Reused when resuming that pending run; contains no path separators or traversal components. |
| `<service>` | Operator-selected values.service_id: lowercase ASCII slug of at most 31 characters, validated for host account/unit names; e.g. order-worker. Used consistently as user, group, unit basename and deployment path component. |

When relevant, the AI coding agent may propose and develop a dedicated host test package. The operator selects it explicitly through `features.host_tests`; document purpose, probes, privileges, dependencies and warning policies in product `docs/HOST-TESTS.md`. New dependencies still need explicit approval. Without this option, mandatory lifecycle safety, readiness and first-operation checks remain; a dedicated test package is not required.

## Execution contract

Once selected, the package MUST run on the actual deployment host during EVERY install and update, including unchanged reruns. Provide bounded `host_preflight` checks before dependent activation and `host_smoke` checks afterward. Resume interrupted runs by rerunning checks whose evidence may be stale; do not skip checks merely because a previous run passed. A preflight failure prevents activation; a post-activation failure reports the actual running state and follows the documented recovery procedure.

Use the approved pytest/pytest-asyncio tooling when appropriate, or a standard-library runner when sufficient. The lifecycle orchestrator runs as root, but runtime access probes MUST execute under the project service user and relevant application DB/broker identity. Separate privileged host inspection from runtime probes. Use read-only checks or isolated disposable resources, deadlines and cleanup; never mutate production business data or expose credentials. SELinux probes and related dependencies exist ONLY for `selinux_mode = "active"`; disabled mode omits them entirely, rather than producing warnings about missing SELinux tests.

Ship source under `tests/host/` and the matching installed release's tests under `host-tests/`. Document test-tool environment and exact approved dependencies. Expose `scripts/host-check` to rerun the same installed tests; invoke as root or sudo from the checkout's `scripts/` directory. Mutating tests/helpers share the lifecycle lock; avoid acquiring it twice when called inside install/update.

## Results and operator decisions

| State | CLI appearance | Meaning and required action |
| --- | --- | --- |
| PASSED | Green plus literal `PASSED` | Check satisfied. Continue automatically. |
| FAILED | Red plus literal `FAILED` | Required condition failed, test crashed, timed out or could not run a required probe. Stop progression, exit nonzero and retain pending/recovery state. An operator cannot turn this into a warning or bypass it at the warning prompt. |
| WARNING | Yellow plus literal `WARNING` | A documented noncritical/degraded condition whose consequences are safe to delegate to the operator. Print check ID, sanitized finding, impact and suggested correction, then prompt in the CLI for a decision. |

Use color on capable terminals, but always include state words and check IDs. Respect `NO_COLOR`, redirected output and terminals without ANSI support; plain text and structured reports retain identical semantics. Do not rely on color alone. Emit one result per check plus a summary of passed/failed/warning counts, accepted warnings, and the actual deployment outcome. A skipped required test is a failure, not a pass; a non-applicable optional probe is explicitly identified as not applicable and excluded from passed counts.

For EACH warning, prompt during the install/update process: `Warning <check-id>: [c]ontinue accepting this warning, [r]etry after correction, [a]bort (default: abort)`. Here `<check-id>` is the stable identifier assigned to that check in the product test manifest, not a shell command or path. Retry re-executes the affected check and any invalidated prerequisites. Continue records explicit acceptance for this specific warning, revision and run; it does not waive later warnings or future runs. Abort preserves pending state and exits nonzero. Empty input, EOF, unavailable terminal or prompt timeout means abort; never silently accept or use a blanket `--yes` bypass. A root process launched with sudo still prompts the invoking operator through the controlling terminal when available. Document the prompt timeout and safely handle interruption while holding the lifecycle lock.

Warnings must not cover failed credential/authorization checks, unsafe permissions, invalid live configuration, schema corruption, failed required migrations or lack of mandatory readiness. Classify these as FAILED. The product must define each warning's precise condition and consequences before implementation; arbitrary exceptions cannot be downgraded to warnings. If hard failures and warnings coexist, failures take precedence and no warning acceptance can permit progression.

Store sanitized results and the operator's continue/retry/abort decisions in `/var/lib/<service>-lifecycle/reports/<run>.json` and reference the report in the lifecycle journal. `<service>`, `<run>` and `<checkout>` are defined in [deployment inventory](DEPLOYMENT.md). Record check IDs, revision, phase, identity, durations and outcomes; omit credentials and raw sensitive payloads. After all required checks pass and every warning is explicitly accepted, completion may exit zero but must say `Completed with accepted warnings` rather than `All checks passed`. Otherwise exit nonzero. Define stable exit codes for hard failure, operator abort and missing input in product operations docs.

## Required tests for the runner

Verify green pass, red failure and yellow warning output; no-color/redirected output; continue/retry/abort; blank input, EOF, no terminal and timeout; multiple warnings; mixed warnings and failures; interrupted prompts; repeated unchanged install/update; preflight vs post-activation failure; and truthful reports/exit codes. Ensure accepted warnings are scoped to one run and no secret appears in output or reports. These runner tests are development tests; real-host probes still need evidence from each selected host release.
