# Account integration

The operator registers an existing Telegram user account through the local CLI. Telethon authenticates with an application ID and a protected application hash. Registration may require a one-time code and account-specific second factor. The installer must support zero accounts without prompting for these credentials. Supply them when enabling the first account.

Assign each account an opaque local identifier and store its session under a private account-specific directory. Keep sessions and SQLite sidecars accessible only to the service identity. Registration and service restart must coordinate session ownership. Reuse existing authorized sessions, report revoked sessions through CLI status and await explicit reauthorization. Handle temporary disconnects and server-directed waits per account.

Monitor only configured sources accessible to each account. Limit upstream actions to authentication and reads. Scope edits and deletions to a verified source before delivery. The handler matches unscoped deletion notices only to an unambiguous previously observed nonchannel post on the same account. Sources can omit deletion updates entirely. New-message, service-action, edit and deletion handlers are tested with synthetic account transports. Real credentialed verification remains pending.

## Provisioning

Use Telethon 1.46.0. Register the API application with the operator account and place its numeric ID in the account section of /etc/messenger-read-only/config.ini. The API hash is a single UTF-8 value in the file selected by api_hash_file. Operators running the following commands in a root shell can provision the initial hash without passing it as a command-line argument. The noclobber option protects an existing file.

```bash
umask 077
(set -o noclobber; systemd-ask-password "Application API hash" > /etc/messenger-read-only/secrets/telegram-api-hash.secret)
chown root:messenger-read-only /etc/messenger-read-only/secrets/telegram-api-hash.secret
chmod 0640 /etc/messenger-read-only/secrets/telegram-api-hash.secret
systemctl restart messenger-read-only.service
```

Follow the account-add example in the root README. Enter the phone number, one-time login code and second factor when requested in the local terminal. Reauthorizing an existing label requires stopping the service and reusing the intended upstream identity. Dialog discovery acquires the same exclusive session-maintenance lock. New accounts become visible to the running service on its next two-second poll.

The integration uses account-scoped new-message, raw service-action, edit and deletion handlers. A revoked authorization appears in status as reauthorization_required. Check connectivity and the private application credential file if the state shows connection_or_configuration_error. Store each session under /var/lib/messenger-read-only/sessions in its own private label directory. Never export a session through the HTTP API. Only test real authorization on an operator-supplied account.
