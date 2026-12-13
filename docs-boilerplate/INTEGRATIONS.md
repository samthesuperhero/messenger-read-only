# Optional backend integrations

Consult only the paragraph for a selected integration. Generate each enabled product document with its purpose, trust boundary, setup prompts, bounded failures, acceptance probes and operational recovery.

## External inference

Inference MUST support multiple LLM models configured and available at the same time. In product `docs/INFERENCE.md`, list each operator-approved local model ID, permitted tasks, source (direct provider or aggregator), provider-side model ID, HTTPS API contract, endpoint and authentication method. Two sources may offer the same upstream model name. Select by the unique local ID and resolve the full model configuration together for each request, including concurrent requests. Document any default model and how the caller chooses another.

Each configured model MUST explicitly reference its own supplied credentials. Use root-managed, service-readable files from the deployment inventory. Keep credential values out of INI, selections, URLs, logs and browser code. Example secret-free host configuration (example endpoints use reserved domains):

```ini
[inference.model.draft]
endpoint = https://direct.example/v1
model = writer
credential_file = /etc/order-worker/secrets/inference-draft-api-key.secret

[inference.model.review]
endpoint = https://aggregator.example/v1
model = provider-b/reviewer
credential_file = /etc/order-worker/secrets/inference-review-api-key.secret
```

Validate every enabled entry before activation: require a unique local ID, supported HTTPS endpoint/auth contract, remote model ID and a readable nonempty credential file. Provision or request each missing credential explicitly on install. Preserve existing credentials on update and rerun. For an existing single-model deployment, migrate its endpoint, model and credential reference into an explicitly named entry and preserve its routing. Require operator input for every additional model. Never infer one model's credential from a global key or another model's configuration.

Bind credentials to the selected model's approved destination. Use the backend aiohttp client with separate auth contexts per trust boundary. Prevent cross-origin forwarding of credentials, including on redirects. Define input data policy, timeouts, quotas, retry/billing behavior and response validation per model. Any fallback to another model or aggregator requires an approved routing and data policy and that destination's credentials.

Use deterministic fixtures for two simultaneously enabled models on different sources with distinct synthetic credentials. Send overlapping requests and verify the selected endpoint, provider model ID and credential for each. Test missing credentials, unknown model IDs, provider outage, malformed responses, rate limits and ambiguous billed requests. Verify a failure on one model cannot leak its credential or reroute its data silently. Bound any approved real-host probe and use synthetic input.

## Telegram HTTP bot

In `docs/TELEGRAM-BOT.md` record the selected update-delivery method and allowed chats/users/actions. Use the aiohttp HTTP Bot API with a token-only identity. A webhook requires a reachable protected listener; polling needs outbound HTTP only. Check sender authorization, deduplicate update IDs and persist progress after durable handling. Respect retry-after and bound sends. Scrub token-bearing URLs from logs, exception messages and diagnostic traces. Use a designated test chat for operator-approved end-to-end checks.

## Telegram application identity

In `docs/TELEGRAM-USER.md` document the approved Telethon version (minimum in STACK.md), application ID/hash and the operator-authorized interactive login sequence, including one-time code and second factor if requested. Provision a session once, store it as a protected credential, and enforce a single active client per session. Make repeat install and service restart reuse that session. Bound reconnect and flood waits, distinguish revoked authorization from transient transport failure, and surface an operator action to reauthorize. Never launch an interactive prompt from systemd.

## Protected diagnostics

In `docs/DIAGNOSTICS.md` specify who can enable capture, destination, maximum size, expiry, access control, rotation and deletion. Keep journald sanitized at all times. Use restrictive permissions before writing a capture, redact credentials and sensitive payload fields before persistence and restrict export. Capture starts disabled, expires automatically and stays separate from normal logs. Exercise access denial, rotation, expiry and redaction with synthetic values.
