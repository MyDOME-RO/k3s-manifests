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
free capacity in `vg_k3s_openebs`. Replication is not a backup: configure and test
PostgreSQL backups separately before relying on this installation.
