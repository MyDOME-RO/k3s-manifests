# k3s-manifests

Kubernetes manifests for the MyDOME K3s cluster.

## Manifest validation

The GitHub Actions workflow runs on pull requests, pushes to `main`, and manual
dispatch. It checks YAML syntax and duplicate keys, tests the validation
helpers, builds every Kustomize target, checks local Flux source paths, and
validates rendered Kubernetes and custom resources against pinned schemas.
Unknown schemas fail validation. The Kubernetes version is pinned to 1.36.7.

CI does not receive the SOPS age key. It checks the encrypted Secret's
structure, but cannot verify the decrypted values or SOPS MAC. Helm chart
contents, live cluster compatibility, and reconciliation are not tested.

## kube-vip and ServiceLB

kube-vip owns the `traefik-vip` LoadBalancer Service. The Ansible K3s deployment
playbook disables bundled ServiceLB on every server after install/upgrade and
before Flux bootstrap, using a configuration drop-in to preserve the existing
server settings. It restarts servers one at a time only when the drop-in
changes. This is required even with
`loadBalancerClass`: K3s v1.36.7+k3s1's ServiceLB EndpointSlice handler can clear
another controller's LoadBalancer status when endpoints change, preventing
kube-proxy from routing traffic to the VIP.

After the K3s restart phase, the playbook pauses for 60 seconds before Flux
bootstrap. It then waits for the kube-vip DaemonSet to exist, restarts it once
per cluster to republish service VIPs, waits for the rollout, and verifies that
`traefik-vip` again reports `172.16.11.110`. These steps are skipped in Ansible
check mode.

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
sops edit infrastructure/cert-manager/pki/mydome-root-ca.sops.yaml  # edit
sops encrypt -i path/to/new-secret.sops.yaml                      # new file
```

A Kustomization that applies encrypted files needs
`spec.decryption: {provider: sops, secretRef: {name: sops-age}}`.

## Root CA

`infrastructure/cert-manager/pki/mydome-root-ca.sops.yaml` holds the MyDOME K3s
Root CA (ECDSA P-384, valid until 2046-12-17, `pathlen:1`). It was generated
outside the cluster, so a rebuilt cluster keeps the same root and clients keep
trusting it. cert-manager only uses it through the `mydome-root-issuer`
ClusterIssuer to sign the intermediates; it never renews the root itself.
The public certificate is `infrastructure/cert-manager/pki/mydome-root-ca.crt`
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
