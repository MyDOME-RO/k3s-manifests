# Vaultwarden

The `vaultwarden` Flux Kustomization deploys Vaultwarden 1.37.5 at
`https://vaultwarden.k3s.mydome.ro`. Point DNS at the Traefik VIP and trust the
MyDOME root CA on clients. HTTP redirects to HTTPS.

Vaultwarden uses the `vaultwarden` PostgreSQL database on the shared
`postgres-db` CloudNativePG cluster. The database and role are declared in
`infrastructure/postgresql`. PostgreSQL traffic uses TLS with `verify-full` and
the trust-manager CA bundle.

Public signups are limited to `@mydome.ro` addresses. Invitations are disabled;
enable them only after defining an operational invitation workflow and mail
configuration.

## Email

Vaultwarden submits mail to `smtp-relay.smtp-relay.svc.cluster.local:25`.
The Vaultwarden namespace is permitted by the relay's NetworkPolicy, provided
the cluster enforces NetworkPolicies. This internal connection is unauthenticated
and unencrypted; the relay uses authenticated, certificate-verified STARTTLS
to the upstream mail server. Vaultwarden configures `vaultwarden@mydome.ro`
as its sender, but the relay replaces both the envelope sender and From header
with its upstream account.

The relay does not queue mail and its health checks do not verify delivery.
After deployment, send a test email to an authorized mailbox and check relay
logs and receipt. Vaultwarden admin settings stored in `/data/config.json`
can override environment configuration. Invitations remain disabled.

Database credentials exist as separate SOPS-encrypted Secrets in the
`postgresql` and `vaultwarden` namespaces. Keep their generated values
synchronized when deliberately rotating the password. Changing the Secret is
reloadable by CloudNativePG, but Vaultwarden must be restarted after rotation:

```sh
kubectl -n vaultwarden rollout restart deployment/vaultwarden
```

The `/data` PVC contains RSA keys and other Vaultwarden file state. Preserve it
alongside database backups. The database itself is retained if its declarative
Database resource is deleted.

## Backups

`vaultwarden-backup` runs daily at **03:00 Europe/Bucharest**. It copies `/data`
while Vaultwarden remains online, then dumps the PostgreSQL database over
TLS with `verify-full`. **These are not a transactionally consistent pair**:
changes during the backup can leave missing or mismatched attachments and other
files after recovery. A successful backup is not proof of recoverability.
Test restores regularly in an isolated environment.

SeaweedFS can change the root directory's reported metadata while it is being
read. The archive step logs and tolerates that specific root-directory warning;
changes reported for individual files or other archive errors still fail the
Job. This does not make online backups transactionally consistent.

Each completed backup is a timestamped directory under
`nas.mydome.ro:/volume4/Backups/k3s-applications/vaultwarden` containing a PostgreSQL
custom-format dump, a compressed data archive and SHA-256 checksums. A backup
is published only after both parts are read and validated; matching completed
backups older than 14 days are removed after a successful backup. Interrupted
Jobs can leave hidden partial directories that require manual inspection and
cleanup. Monitor Job failures and backup age.

The NAS directory must be writable by UID/GID 26, and the export must be
reachable from all K3s nodes. Backups contain sensitive database contents and
Vaultwarden private keys: the files are **not encrypted by this job**. Restrict
NAS access, use encrypted storage or a separate encryption mechanism, and
preserve the SOPS decryption key separately. Backups use node-local ephemeral
space for the compressed data; restore needs space for both backup components.
The backup pod must schedule on the Vaultwarden pod's node to share its
ReadWriteOnce PVC. Its root init container reads the PVC read-only to include
files owned by other users. Unsupported archive entries, such as symlinks,
fail the backup rather than producing an unsafe restore.

Trigger a backup manually:

```sh
kubectl -n vaultwarden create job --from=cronjob/vaultwarden-backup \
  vaultwarden-backup-manual-$(date +%s)
```

## Recovery

`vaultwarden-restore` is a **suspended CronJob used only as a manual Job
template**. Never unsuspend it. It selects the latest completed backup and
replaces production database and file data; there is no automatic pre-restore
database backup. Restoring requires downtime. Confirm the Kubernetes context,
desired backup and maintenance window first. To use an older recovery point,
move newer completed directories out of the backup directory before starting
the Job. Do not remove the only copy of any backup.

PostgreSQL, the database and role, NAS, Secrets, CA ConfigMap and PVC must
already exist. The PVC must have enough space for both the current and restored
data. The Job prefers the Vaultwarden node because of the ReadWriteOnce PVC;
if it remains pending due to a volume attachment conflict, coordinate the
maintenance window and safely stop Vaultwarden before retrying. Do not run
other backups, restores, or clients against the database during recovery.
Restrict who can create Jobs in this namespace: this template has access to
private keys and can replace production data and pause Flux reconciliation.

```sh
RESTORE_JOB=vaultwarden-restore-$(date +%s)
kubectl -n vaultwarden create job --from=cronjob/vaultwarden-restore "$RESTORE_JOB"
kubectl -n vaultwarden logs -f "job/$RESTORE_JOB" -c restore --pod-running-timeout=120s
kubectl -n vaultwarden describe job "$RESTORE_JOB"
kubectl -n vaultwarden rollout status deployment/vaultwarden --timeout=300s
```

If staging fails, inspect the `stage-backup` init container logs. The Job
validates checksums, reads the full dump and archive, acquires a restore Lease,
pauses the parent and Vaultwarden Flux Kustomizations and scheduled backups,
waits for backup Jobs, stops Vaultwarden and checks for other database clients.
It moves existing PVC contents to `/data/.vaultwarden-restore-previous`,
extracts the archive, and restores the database in a single transaction.
`pg_restore --clean` replaces objects present in the dump but does not remove
unrelated objects absent from it. After successful recovery it attempts to
restore the prior replica and suspension settings. Verify login, vault data,
attachments, and a fresh backup before considering recovery complete.

After verification and after preserving any needed old data elsewhere, remove
`/data/.vaultwarden-restore-previous` from the PVC. It is intentionally excluded
from new backups; while it exists, another restore refuses to start.

If recovery or resumption fails after maintenance begins, the Job retains its
Lease and does **not** automatically resume remaining resources. A partial
resumption may already have restarted Vaultwarden. Node loss or forced
termination can also leave maintenance state behind. Inspect the Job logs for
the original replica and suspension settings, database transaction outcome,
and which resume steps completed. Keep Vaultwarden stopped while deciding
whether to repair, retry or recover the prior PVC contents. A committed
database restore is not rolled back if a later step fails.

Only after confirming no restore Job is active and repairing the data and
maintenance state, restore the original deployment replicas and the original
`spec.suspend` values for `flux-system` and `vaultwarden` Kustomizations in
`flux-system` and the `vaultwarden-backup` CronJob. Then remove a stale lock:

```sh
kubectl -n vaultwarden delete lease vaultwarden-restore-lock
```

Manually created Jobs are not removed by CronJob history limits; delete them
when no longer needed.
