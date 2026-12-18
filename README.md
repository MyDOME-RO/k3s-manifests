# k3s-manifests

Kubernetes manifests for the MyDOME K3s cluster.

## Secrets (SOPS + age)

Files named `*.sops.yaml` are encrypted with [SOPS](https://getsops.io) for the
age recipient in [.sops.yaml](.sops.yaml); only `data`/`stringData` is
encrypted. Flux decrypts them with the `flux-system/sops-age` Secret, which
Ansible creates from the vault variable `vault_flux_sops_age_key`.

The private key lives locally in `.sops/age.agekey` (Git-ignored). To restore
it on a new machine, copy `vault_flux_sops_age_key` from the Ansible vault
into that file with mode `0600`.

```sh
export SOPS_AGE_KEY_FILE="$PWD/.sops/age.agekey"
sops edit applications/cert-manager/pki/mydome-root-ca.sops.yaml  # edit
sops encrypt -i path/to/new-secret.sops.yaml                      # new file
```

A Kustomization that applies encrypted files needs
`spec.decryption: {provider: sops, secretRef: {name: sops-age}}`.

## Root CA

`applications/cert-manager/pki/mydome-root-ca.sops.yaml` holds the MyDOME K3s
Root CA (ECDSA P-384, valid until 2046-12-17, `pathlen:1`). It was generated
outside the cluster, so a rebuilt cluster keeps the same root and clients keep
trusting it. cert-manager only uses it through the `mydome-root-issuer`
ClusterIssuer to sign the intermediates; it never renews the root itself.
The public certificate is `applications/cert-manager/pki/mydome-root-ca.crt`
for distribution to clients.

Keep an offline copy of the age key (and Ansible vault password): losing both
the cluster and the key means losing the root CA.

## Headlamp login

The chart's built-in `headlamp` ServiceAccount is bound to `cluster-admin`.
For administrator login, the separate `headlamp-admin-user` ServiceAccount is
bound to `cluster-admin`. After Flux reconciles, create a 1-year login token
on a server and paste it into Headlamp:

```sh
sudo k3s kubectl -n headlamp create token headlamp-admin-user --duration=8760h
```

Treat the token as a cluster-admin credential. To revoke access, remove the
`headlamp-admin-user` ClusterRoleBinding or ServiceAccount and reconcile it
with Flux; deleting the account invalidates its outstanding tokens without
affecting the Headlamp application account.
