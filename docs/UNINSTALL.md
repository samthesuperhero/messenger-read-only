# Manual removal on Fedora 43

This runbook covers the 0.1.5 inventory. Deployment and removal verification on a disposable Fedora 43 host is pending. Run commands individually as root in one shell. Stop on an unexpected owner, mount, process or active lifecycle operation. Save required exports outside the deployment before removing anything. Database and session removal are irreversible. The state tree includes legacy, active, superseded and interrupted session generations. Review all corresponding authorizations before removal. Removal of state.sqlite3 also destroys pending inbox batches and unacknowledged deliveries. Review blocked work and any outstanding jobs before removal. Delivery and retention records share the state database. No additional service or database path was introduced. Deleting the database removes the membership directory and resets observation sequences. Coordinate this reset with consumer owners before reusing an account and source identity.

The shell variables below hold the numeric service identity, a private temporary checklist directory and the active lifecycle lock descriptor. Record the UID/GID from the last successful manifest if resuming after account deletion. The operator-owned checkout and shared RPMs remain under host administration.

```bash
test "$(id -u)" = 0
hostnamectl
uid=$(id -u messenger-read-only)
gid=$(getent group messenger-read-only | cut -d: -f3)
auditdir=$(mktemp -d /root/messenger-read-only-teardown.XXXXXXXX)
umask 077
exec 9>>/run/lock/messenger-read-only-lifecycle.lock
flock -n 9
cp -a /var/lib/messenger-read-only-lifecycle/manifest.json "$auditdir/"
cp -a /var/lib/messenger-read-only-lifecycle/state.json "$auditdir/"
cat "$auditdir/manifest.json" "$auditdir/state.json"
findmnt -rn -o TARGET
systemctl cat messenger-read-only.service
```

Prevent new install, update and helper invocations until removal finishes. Compare real paths, mounts, saved ownership, pending runs, retired sibling backups and any release-specific resources with the manifest. Keep the checklist available through the final checks. Inspect the original checkout for local changes with `git status --short` there.

```bash
systemctl disable --now messenger-read-only.service
systemctl is-active messenger-read-only.service
pgrep -a -u "$uid"
ss -lntp
```

Proceed when the unit is inactive, the service UID has no processes and its listener is gone. Revoke each dedicated account session through the account owner's active-session management and withdraw consumer credentials with the consumer operators. Confirm the correct identities before revoking them.

```bash
rm -f -- /etc/systemd/system/messenger-read-only.service
systemctl daemon-reload
systemctl reset-failed messenger-read-only.service
rm -rf --one-file-system -- /opt/messenger-read-only
rm -rf --one-file-system -- /etc/messenger-read-only
rm -rf --one-file-system -- /var/cache/messenger-read-only
rm -rf --one-file-system -- /var/lib/messenger-read-only
rm -rf --one-file-system -- /run/messenger-read-only
```

A missing unit on reset-failed is expected after removal. Inspect the saved manifest for retired files outside the removed directories and remove each individually after verifying its exact owner and path. Verify each retired path is absent before removing lifecycle records.

```bash
rm -rf --one-file-system -- /var/lib/messenger-read-only-lifecycle
find /etc /opt /var /run -xdev \( -uid "$uid" -o -gid "$gid" \) -print
userdel messenger-read-only
if getent group messenger-read-only; then groupdel messenger-read-only; fi
flock -u 9
exec 9>&-
lslocks
```

Confirm the lock has no holders or waiters and new lifecycle invocations are still excluded. Inspect additional deployment filesystems from the mount inventory for residual UID/GID ownership. Investigate every result before removing any residual.

```bash
rm -f -- /run/lock/messenger-read-only-lifecycle.lock
getent passwd messenger-read-only
getent group messenger-read-only
systemctl list-unit-files messenger-read-only.service
pgrep -a -u "$uid"
ss -lntp
for path in /etc/systemd/system/messenger-read-only.service /opt/messenger-read-only /etc/messenger-read-only /var/lib/messenger-read-only /var/cache/messenger-read-only /run/messenger-read-only /var/lib/messenger-read-only-lifecycle /run/lock/messenger-read-only-lifecycle.lock; do if test -e "$path" || test -L "$path"; then echo "Residual: $path"; fi; done
```

Expect no matching identity, unit, service process, bound service port or residual path. Record any unresolved external revocation and retain the checklist until resolved. After verification remove only the checklist files created above.

```bash
rm -f -- "$auditdir/manifest.json" "$auditdir/state.json"
rmdir -- "$auditdir"
```
