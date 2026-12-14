# Development roadmap

The operator deferred the remaining work from both reviews on 14.12.2026. The initial production workload is two accounts monitoring several human-run chats with low traffic. The entries below use the second review's numbering. Existing items from the first review are folded into the corresponding entries.

| Finding | Deferred work |
| --- | --- |
| 1 — Unscoped deletion attribution | Keep current basic-group attribution. Telegram gives private chats and basic groups one ID sequence per account, and the lookup excludes channels. Reopen if evidence shows a wrong-source deletion under that model. |
| 2 — Same-second edit reversion | Derive a stable event identity from the native occurrence, preserve retries across rollout and verify equal-time edit/reversion and inbox replay. Revisit if automated editors become common. |
| 3 — Inbox replay after departure | Preserve staged observations that were admitted before departure and still have valid consumer grants, or report a gap if delivery must be withheld. Test a restart between staging and fan-out followed by membership loss. |
| 4 — Incomplete review checkout | The pushed source release contains the locked wheels and reconciliation example. Add a future clean-clone or release-artifact completeness gate covering the offline artifact closure and standard test collection. |
| 5 — Missing checkpoints on startup | Detect a missing established account or channel position before login or discovery can seed a new one. Distinguish incomplete restores from new monitoring and report a gap when prior recovery state is missing. |
| 6 — Secondary sender lifetime | Return all cross-data-center borrows on migration, cancellation and failure. Cover repeated and chained migrations. |
| 7 — Callback concurrency | Enforce the configured limit when retries change queue order and other requests are active. Cover both active and newly due rows. |
| 8 — Reused callback credentials | Decide and test a rotation-compatible policy for detecting and rejecting reuse across consumers. Prioritize if consumers operate in separate trust domains. |
| 9 — Deletion lookup | Add an account/post/source index with a populated-ledger migration, query-plan check and a large deletion-batch fixture. Revisit as the retained post ledger grows. |
| 10 — Synchronous cache sweep | Measure sweep duration when attachment use grows. If requests stall, process bounded batches and retain the existing lease and cutoff checks. |
| 11 — Backfill date ordering | Keep the date-descending history assumption pending evidence of an out-of-order native message date in a live history response. If confirmed, test pagination and recovery across the affected boundary. |
| 12 — Immediate login success | Track as login hardening. If this branch becomes applicable to the provisioning flow, verify the human identity and phone before any registration is published. Preserve the existing operator warning and logout policy. |
