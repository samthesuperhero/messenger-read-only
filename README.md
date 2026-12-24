# messenger-read-only

Monitor existing one-to-one Telegram chats with people or bots, and groups and channels your registered user accounts have joined. The service sends new posts, edits and observed deletions to local HTTP consumers.

Live events and history snapshots include [sender details](contract/HTTP.md#sender-attribution) when available. Consumers receive the sender ID, username and visible name. Account-specific contact names can be private, so review recipient access before enabling delivery.

## 1. Install

Use **Fedora Linux 43 x86_64** with Python 3.14, Git and SELinux disabled. Run these commands in Bash as **root**. If you use sudo, start with `sudo -i`. Keep that shell open for the setup steps.

Start in the directory where you want to keep the repository. Git creates `./messenger-read-only` there. The sample account is `primary` and the consumer is `reader`. The prompts set `source_id` to the signed number from the dialog list and `source_name` to your display label.

```bash
git clone https://github.com/samthesuperhero/messenger-read-only.git ./messenger-read-only
cd ./messenger-read-only
./install --verbose
```

Review the package list when prompted. The installer creates the service account, installs the application and starts the systemd service. You can install with zero accounts and no credentials. Check that the service is ready.

```bash
curl -fsS http://127.0.0.1:8765/ready
```

Expect `{"status":"ready"}`. On a new installation, **skip to step 3**.

## 2. Update an existing installation

Start in the parent directory of the original checkout. Skip `cd` if you are already inside the repository. Keep it clean and [back up state and sessions](docs/OPERATIONS.md#upgrade-to-0116) first. The updater fetches the latest revision itself and briefly stops the old service during an upgrade.

```bash
cd ./messenger-read-only
./update --verbose
curl -fsS http://127.0.0.1:8765/ready
```

You can also run `sudo ./install --verbose` or `sudo ./update --verbose` directly from the repository directory. Existing registrations survive updates.

## 3. Register a user account

From the repository directory in your root or `sudo -i` shell, define this shortcut **once per shell**. It runs the installed CLI as the service account so session files stay accessible to the service. It forwards all arguments unchanged.

```bash
# Continue from the repository directory used above.
mro() { runuser -u messenger-read-only -- /opt/messenger-read-only/current/bin/messenger-read-only "$@"; }
mro status
```

**Before the first account only**, obtain your Telegram application’s numeric API ID and API hash. Open the configuration file and set `api_id` under `[account]`. Save and close the editor.

```bash
vi /etc/messenger-read-only/config.ini
```

Enter the API hash at the hidden prompt. These commands use the default secret path and refuse to overwrite an existing hash.

```bash
(umask 077; set -o noclobber; systemd-ask-password "Application API hash" > /etc/messenger-read-only/secrets/telegram-api-hash.secret)
chown root:messenger-read-only /etc/messenger-read-only/secrets/telegram-api-hash.secret
chmod 0640 /etc/messenger-read-only/secrets/telegram-api-hash.secret
systemctl restart messenger-read-only.service
```

Register an existing human account. `primary` is a local label. Enter the phone number as `+` followed by 7–15 digits, then the login code and two-step password if requested.

```bash
mro account-add primary
mro status
```

Repeat `mro account-add` with a different label for each additional account. For a revoked session, follow the [reauthorization instructions](docs/TELEGRAM-USER.md#provisioning).

## 4. Find and monitor a conversation

Keep the service running. Wait for `mro status` to show `primary` online. The directory includes existing one-to-one chats with people and bots, plus joined groups, supergroups and channels, including archived conversations. Saved Messages, Secret Chats and invitation links are outside the supported directory. Search and registration do not open a chat, start a bot, join a group or mark messages as read.

Search one account by part of a name, exact username, public link or message link. Replace the examples with your own search text. Each command searches the local directory.

```bash
mro source-find primary "Новости"
mro source-find primary "@example_person"
mro source-find primary "@example_channel"
mro source-find primary "https://t.me/example_channel"
mro source-find primary "https://t.me/example_channel/12345"
mro source-find primary "https://t.me/c/1234567890/12345"
```

To start monitoring, use the same search with `--find`. Choose a number if several conversations match. Check the signed ID, name and account, then answer `y`. Even a single match needs confirmation. Press Enter to cancel.

```bash
mro source-add primary --find "Новости"
mro status
```

The service checks the conversation again before saving. If the chat was started or joined recently, refresh its directory and retry. The second command lists all eligible conversations for that account as JSON lines.

```bash
mro source-refresh primary
mro account-dialogs primary
```

For scripts, add a source by its signed decimal ID and display name. Copy the ID as shown. One-to-one chats have positive IDs, and groups and channels have negative IDs. The same directory check applies.

```bash
read -rp 'Group or channel ID: ' source_id
read -rp 'Display name: ' source_name
mro source-add primary "$source_id" "$source_name"
```

### Import a Telegram folder once

Use the account label from step 3. Replace `2` with the ID shown by `folder-list`, or use an exact folder title such as `News`. Name lookup ignores case and accepts canonically equivalent Unicode spellings. Use IDs for numeric names or if names collide after normalization, removal of invisible formatting or terminal sanitization. The directory includes your existing custom and shared folders.

```bash
mro source-refresh primary
mro folder-list primary
mro source-find primary --folder 2
mro source-find primary "Москва" --folder "News"
```

To **choose conversations**, run the following command. Enter row numbers such as `1,3,5-8` or `all`. Check the names and signed IDs and confirm with `y`. Press Enter to cancel.

```bash
mro source-add primary --folder 2
```

To **add every new conversation** in the preview, use the following command and confirm once.

```bash
mro source-add primary --folder 2 --all
```

For **unattended registration without a consumer**, choose one of the following forms. A title alone follows the current name across runs. For a fixed folder use the numeric ID and `--expect-title` with the exact original title, including case and emoji. Replace `2` and `News` with the intended folder's ID and title. Keep the expected title fixed in the script so an unexpected rename or reused ID stops the import.

```bash
mro source-add primary --folder "News" --all --yes
mro source-add primary --folder 2 --expect-title "News" --all --yes
```

Unattended imports select new conversations from a fresh scan. A known title must still identify the same folder uniquely. Telegram can reuse IDs. If both ID and title are reused, these checks cannot distinguish the replacement. Use interactive selection to review the members when that matters.

Registration retries a missing or unavailable cached folder once through the running service. Ambiguous titles require an ID. Interactive imports recheck empty or fully registered folders and refresh after confirmation. Only confirmed conversations are added. If a numeric folder's title changes after the preview, check the second prompt before proceeding.

Existing labels and disabled sources stay unchanged. Folder changes never add or remove registrations automatically. Repeat the import to pick up new members. The commands above register sources without granting consumer access. See [folder subscriptions](#subscribe-a-consumer-to-a-folder-once) to grant access separately or during registration.

### Pause or resume a registered source

Use the account and either the signed ID or the exact display label from `mro status`. These examples assume both selectors refer to the same conversation.

```bash
mro source-disable primary -1000000000007
mro source-enable primary "Team chat"
mro status
```

Both commands accept either form. Use `mro source-disable primary --label 42` for a numeric label. Duplicate labels require the ID. Commands work offline and repeated requests are safe. The status list retains registrations with `enabled` set to 0 or 1. Registering the same ID again does not clear a pause.

Pausing preserves stored data and subscriptions under the existing retention policy. Queued work resumes on enable. Request a separate backfill for missed history. Consumer applications must [filter their UI and XLSX exports](contract/HTTP.md#list-visible-sources) using the enabled grants.

## 5. Register a consumer and subscribe it

The example consumer is called `reader`. It runs on this host and accepts HTTP POST requests at `/live` and `/backfill` on port 9090. Replace the label, secret directory and URLs to match your consumer.

Create two credentials **once per consumer**. Give the consumer the values through its secure configuration. It uses `api.secret` to call the service and `callback.secret` to verify incoming callbacks.

```bash
install -d -o root -g messenger-read-only -m 0750 /etc/messenger-read-only/secrets/reader
(umask 077; set -o noclobber; python3.14 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/messenger-read-only/secrets/reader/api.secret)
(umask 077; set -o noclobber; python3.14 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/messenger-read-only/secrets/reader/callback.secret)
chown root:messenger-read-only /etc/messenger-read-only/secrets/reader/{api,callback}.secret
chmod 0640 /etc/messenger-read-only/secrets/reader/{api,callback}.secret
```

Register both endpoints and their credential files.

```bash
mro consumer-set reader \
  --live http://127.0.0.1:9090/live \
  --history http://127.0.0.1:9090/backfill \
  --api-token-file /etc/messenger-read-only/secrets/reader/api.secret \
  --callback-token-file /etc/messenger-read-only/secrets/reader/callback.secret
```

Grant access to one monitored conversation or use the folder commands below. Use `mro status` to find the signed ID and verify the new route.

```bash
read -rp 'Monitored chat or channel ID: ' source_id
mro subscribe reader primary "$source_id"
mro status
```

Once `reader` is registered, you can add another source and subscribe the consumer in a single confirmed operation. If either step fails, neither change is saved.

```bash
mro source-add primary --find "@example_channel" --consumer reader
```

### Subscribe a consumer to a folder once

Use an existing consumer such as `reader` and an account such as `primary`. Replace `News` with the folder name from `mro folder-list primary`. Choose one command for the access you intend to grant.

**Subscribe registered sources only.** The first command prompts for row numbers such as `1,3,5-8` or `all`. The second selects all eligible rows. Both ask for confirmation. Unregistered conversations stay unregistered.

```bash
mro subscribe reader primary --folder "News"
mro subscribe reader primary --folder "News" --all
```

**Register and subscribe together.** These commands also register selected new conversations. They grant access to selected enabled sources even if you registered them earlier. The service saves new registrations and grants together in one transaction.

```bash
mro source-add primary --folder "News" --consumer reader
mro source-add primary --folder "News" --consumer reader --all
```

Review the account, consumer and signed IDs before answering `y`. Press Enter to cancel. Both workflows skip disabled sources and existing grants. Changes to the Telegram folder never grant or revoke access automatically. Repeat the command for new members and check the routes in `mro status`.

**Unattended grants require both a numeric folder ID and an exact expected title.** Replace `2` and `News` with the intended pair. Keep both fixed across retries. A title alone is rejected with `--all --yes` when granting access. Supply each of `--folder`, `--expect-title` and `--consumer` at most once. The same [folder identity checks](#import-a-telegram-folder-once) apply to both commands.

```bash
mro subscribe reader primary --folder 2 --expect-title "News" --all --yes
mro source-add primary --folder 2 --expect-title "News" --consumer reader --all --yes
```

### Request history for one source

**Optional history request.** Send the last seven days of available history for the same source. Reuse the key to retry this request. Choose a new key for a separate scan.

```bash
mro backfill reader primary "$source_id" 7 --key "initial-week-primary-$source_id"
```

## Operation and reference

For `source_temporarily_unavailable`, [enable DEBUG on Fedora](docs/OPERATIONS.md#diagnose-source-lookups) and repeat the lookup. The service defaults to INFO. Installer `--verbose` affects only the installer.

Version 0.1.16 spaces profile reads at least one second apart per account. During a mandatory pause, authorized lookups receive HTTP 503 with `Retry-After` in seconds. [Cooldown transitions](docs/OPERATIONS.md#profile-cooldowns) appear at INFO.

Attachments download on first access and expire after 60 idle days by default. The installer verifies bundled wheels for offline installation. Run `./install --dry-run --verbose` from the repository root to check prerequisites before installing. To repeat the host checks, run `(cd scripts && ./host-check)` as root.

The upstream client denies unapproved requests, including read receipts, reactions, membership changes and content writes. Only the interactive CLI can log in a user. An authorized attachment download may extend the existing session to the file’s data center.

Release 0.1.9 gives each [attachment](contract/HTTP.md#download-an-attachment) a cross-account ID. Consumers can reuse a completed download by matching the full ID, including the photo or document prefix. Existing queued events retain their original IDs.

Release 0.1.8 adds [source details](contract/HTTP.md#look-up-source-details) for subscribed consumers. For example, an API-authenticated `GET /v1/accounts/primary/sources/-1000000000007` returns the visible profile for that account and signed source ID. Replace both example IDs with the granted values. The account must be online.

The service uses the same live delivery and backfill flow for registered private chats, groups and channels. The service stages monitored updates in SQLite and requests missed changes after verified reconnects. Reauthorization carries forward saved positions for the same human account. Missing positions and channel access errors are reported through `last_possible_gap` in `status`. Review `ingestion_failed` and `pending_updates` alongside the gap timestamp. Backfill can recover accessible snapshots. Historical edits and deletions may be irrecoverable. See [recovery and upgrade guidance](docs/OPERATIONS.md).

The service keeps retrying failed callbacks. Inspect blocked work with `delivery-list reader` for the example consumer. Acknowledged payloads expire after 7 days, terminal jobs after 30 days and settled event IDs after at least 90 days by default. Pending work never expires automatically. See [operational controls](docs/OPERATIONS.md) for safe retry, explicit abandonment and configurable resource limits.

Copy the whole `contract/` directory into the consumer project. It includes the [coding-agent handover and prompt](contract/README.md), [HTTP specification](contract/HTTP.md), schemas and test fixtures. Operators can inspect the [deployment inventory](docs/OPERATIONS.md), [account setup](docs/TELEGRAM-USER.md) and [manual removal procedure](docs/UNINSTALL.md).

New live and backfill events include a per-account, per-source observation sequence and message timestamps. The 0.1 envelope stays compatible with pending deliveries from older releases. Use the [consumer merge rules](contract/HTTP.md#reconcile-a-post) and [tested Python example](examples/reconcile.py) to prevent late snapshots and retries from undoing edits or resurrecting deleted posts.

The [development guide](docs/DEVELOPMENT.md) includes the local test commands and verification limits. The kit validator rejects Fedora 43 under its built-in Fedora 44 floor. The [profile](docs/PROFILE.md) records the operator-approved exception.
