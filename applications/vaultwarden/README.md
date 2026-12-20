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
