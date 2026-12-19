# Semaphore UI

The `semaphoreui` Flux Kustomization deploys Helm chart 17.0.0 with the published
MyDOME image `ghcr.io/mydome-ro/semaphoreui:v2.20.23`, including Proxmox Python
dependencies. The chart's bundled databases are disabled.

Semaphore connects to `postgres-db-rw.postgresql.svc.cluster.local:5432`,
database/user `semaphoreui`, with PostgreSQL `sslmode=verify-full`. Trust-manager
distributes the CA bundle into the `semaphore` namespace. Both the admin init
container and the application mount that bundle.

Ingress: `https://semaphoreui.k3s.mydome.ro`. Point DNS at the Traefik VIP and
trust the MyDOME root CA on clients. HTTP redirects to HTTPS.

This is a fresh installation, not a migration. The PostgreSQL bootstrap and
Semaphore database Secrets have matching SOPS-encrypted credentials. Keep them
synchronized when deliberately rotating the database password; editing the
bootstrap Secret alone does not change an existing PostgreSQL role's password.
Preserve `semaphoreui-auth.sops.yaml`, especially `accesskeyEncryption`, when
restoring Semaphore: losing that key makes stored access credentials unusable.
Restart the deployment after updating existing Secrets.

## Active Directory login

Login uses LDAPS at `mydome.ro:636`, searching `DC=mydome,DC=ro` by
`sAMAccountName`. Only enabled user accounts with direct or nested membership
in `CN=SemaphoreUI-Access,OU=Groups,DC=mydome,DC=ro` can sign in through LDAP.
The `coredns-custom` Flux Kustomization forwards `mydome.ro` queries to the
internal AD DNS servers `172.16.11.10` and `172.16.11.11`. Without this split DNS,
pods resolve the AD domain to public Cloudflare addresses and LDAP times out.
Other DNS zones retain K3s's default forwarding. The customization uses K3s's
supported `coredns-custom` ConfigMap; do not edit its managed main Corefile.
After changing the custom configuration, verify pod DNS resolution and roll
`deployment/coredns` in `kube-system` if the reload has not picked it up.
The bind credentials are in `semaphoreui-ldap.sops.yaml`. AD accounts need
`mail` and `displayName` attributes for Semaphore's user mapping.
The local `.semaphoreui.npa.credentials` source file is ignored by Git. It uses
`dn: <bind DN or username>` and `pass: <password>` lines; rotate the encrypted
Secret when changing bind credentials, then restart the deployment.

**Certificate verification is disabled by request.** Traffic is encrypted,
but an attacker can impersonate the LDAP server and capture credentials.
For production, distribute the AD CA (including old/new CAs during rotation)
and set `SEMAPHORE_LDAP_TLS_SKIP_VERIFY` to `"false"`.

Local password login is disabled.
AD group membership grants login access, not automatic Semaphore administrator
or project permissions. The selected AD administrator's username, email and
display name are encrypted in `semaphoreui-auth.sops.yaml`. A Helm post-renderer
overrides the chart's local-admin initialization to create this administrator
with `--external`, without an AD password. Its first LDAP login links the
directory identity to the pre-created external account. This requires
Semaphore's default `external_auth_email_matching=auto`.

This bootstrap is for a fresh installation: an existing local account with the
same login must be explicitly linked to LDAP before disabling local login.
Assign other users' permissions separately using the AD administrator.
Removing a user from AD's group blocks subsequent LDAP logins;
revoke existing sessions/tokens separately when immediate removal is needed.

The work directory is ephemeral (repository clones and temporary job files);
application state is in PostgreSQL. The database has three node-local instances
on the labeled etcd nodes with required hostname anti-affinity. Each node needs
free capacity in `vg_k3s_openebs`.

## Database backups

`semaphoreui-db-backup` runs daily at **02:30 Europe/Bucharest**, dumping the
`semaphoreui` database with PostgreSQL 18 `pg_dump` and TLS `verify-full`.
It mounts the NAS export `nas.mydome.ro:/volume4/Backups` and writes to
`k3s-postgresql-master/sempahoreui` (folder spelling is intentional).
The directory must be writable by UID/GID 26, and NFS must allow all K3s nodes.

Custom-format dumps are written with restricted permissions to `.partial`
files, checked with `pg_restore --list`, and then renamed to `.dump`.
Only matching completed dumps older than 14 days are deleted, after a successful
backup. Failed jobs remain visible; monitor CronJob/Job failures.
The archive check does not replace a restore test.

To trigger an additional backup:

```sh
kubectl -n semaphore create job --from=cronjob/semaphoreui-db-backup \
  semaphoreui-db-backup-manual-$(date +%s)
```

This is a database-only logical backup, not cluster/PITR recovery. Preserve
`semaphoreui-auth.sops.yaml` and its SOPS decryption key separately: the database
dump cannot recover stored credentials without the original
`accesskeyEncryption` key.

## Database recovery

`semaphoreui-db-restore` is a **suspended CronJob used only as a manual Job
template**. Never unsuspend it: recovery must not run on a calendar schedule.
Triggering it replaces production data with the latest completed NAS dump.
It does not create a pre-restore backup or preserve a copy of current data.

### Usage

Check the Kubernetes context and plan a maintenance window. PostgreSQL, the
`semaphoreui` database/role, NAS, Secrets and CA ConfigMap must already exist.
After total cluster loss, rebuild those first. Preserve the original
`accesskeyEncryption` key; recovery cannot regenerate it.

Coordinate external runners and in-flight automation before triggering.
The Job stops the Kubernetes Semaphore deployment, not external processes or
changes already made by automation. Restored schedules may execute when
Semaphore restarts. Confirm the latest backup is the desired recovery point.

```sh
RESTORE_JOB=semaphoreui-db-restore-$(date +%s)
kubectl -n semaphore create job --from=cronjob/semaphoreui-db-restore \
  "$RESTORE_JOB"
kubectl -n semaphore logs -f "job/$RESTORE_JOB" --pod-running-timeout=120s
kubectl -n semaphore get job "$RESTORE_JOB"
kubectl -n semaphore rollout status deployment/semaphoreui --timeout=300s
```

The Job has no automatic retries. `Complete` means the restore and resumption
succeeded; `Failed` means at least one failed. Inspect logs rather than treating
an available website as proof of a successful restore.

### Automated workflow

1. Acquire a Kubernetes Lease to prevent concurrent manual restores.
2. Select the highest UTC timestamp matching
   `semaphoreui-YYYYMMDDTHHMMSSZ.dump` in the NAS folder. Ignore `.partial` and
   unrelated files. Read/decompress the entire archive before stopping services.
   No completed archive or an invalid archive fails without maintenance changes.
3. Pause parent/child Flux Kustomizations, the HelmRelease and daily backups.
   Parent suspension temporarily pauses production GitOps definition updates.
4. Scale Semaphore to zero, wait for its pods and outstanding backup Jobs,
   and refuse recovery if other clients remain connected to its database.
5. Run PostgreSQL 18 `pg_restore --clean --if-exists --single-transaction
   --no-owner --no-acl --exit-on-error` with TLS verification, then `ANALYZE`.
   Existing objects represented in the archive are replaced; objects not in the
   archive are not automatically removed. This is not empty-database/PITR recovery.
6. On success **or failure**, attempt to restore the original replica count
   and suspension settings, waiting for Semaphore availability. Normally enabled
   resources are resumed; previously suspended resources remain suspended.
   Any restore or resumption error makes the Job fail. NFS is mounted read-only.

A restore error inside the transaction rolls back its database changes.
A failure after commit (for example, `ANALYZE` or application startup) does
not undo the successful restore. No pre-restore copy exists to recover newer data.
After completion, verify AD login, projects, templates and stored credentials,
then run a harmless task and a fresh backup.

### Failure handling

Ordinary exceptions and termination signals attempt resumption. API outages,
node loss, forced deletion or SIGKILL can prevent cleanup: automatic resumption
cannot be guaranteed under those conditions. Check deployment replicas,
Flux/Helm/backup suspension settings and restore Job logs before intervention.
The Lease intentionally blocks further restores after interrupted cleanup.

Only after verifying that **no restore Job is still running**, clear a stale
lock if needed:

```sh
kubectl -n semaphore delete lease semaphoreui-db-restore-lock
```

Use the resource names listed above to repair maintenance state if necessary;
do not trigger another restore as a substitute for cleanup. Restrict permission
to create Jobs in `semaphore`: this template can modify production data and
temporarily pause reconciliation. Delete completed/failed manual Jobs explicitly
when no longer needed; CronJob history limits do not manage manually created Jobs.
