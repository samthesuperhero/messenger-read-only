# Development roadmap

The operator deferred these review findings on 14.12.2026. The numbers identify findings from the original review.

| Finding | Deferred work |
| --- | --- |
| 7 — Callback concurrency | Enforce the configured limit when retries change queue order and other requests are active. Cover both active and newly due rows. |
| 8 — Deletion lookup | Add an account/post/source index with a populated-ledger migration, query-plan check and a large deletion-batch fixture. |
| 3 — Same-second edit reversion | Derive a stable event identity from the native occurrence, preserve retries across rollout and verify equal-time edit/reversion and inbox replay. |
| 2 — Secondary sender lifetime | Return all cross-data-center borrows on migration, cancellation and failure. Cover repeated and chained migrations. |
| 10 — Reused callback credentials | Decide and test a rotation-compatible policy for detecting and rejecting reuse across consumers. Prioritize if consumers operate in separate trust domains. |
| 5 and 9 — Incomplete review checkout | The current source release contains the locked wheels and reconciliation example. Keep a future clean-clone or release-artifact completeness gate on the roadmap. Verify both the offline artifact closure and standard test collection. |
