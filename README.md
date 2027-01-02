# k3s-manifests

Kubernetes manifests for the MyDOME K3s cluster.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the issue, branch and pull request workflow.

## Manifest validation

The GitHub Actions workflow runs on pull requests, pushes to `main`, and manual
dispatch. It checks YAML syntax, duplicate keys, Actions workflows, and
unencrypted Kubernetes Secret payloads in tracked YAML and Kustomize output.
It tests the validation helpers, checks local Flux source paths, and builds
every Kustomize target. It also renders the repository's Flux HelmReleases and
K3s HelmCharts using their configured chart versions and inline values. Rendered
resources are checked against pinned schemas; unknown schemas fail validation.
The Kubernetes version is pinned in the workflow.

CI does not receive the SOPS age key. It checks the encrypted Secret's
structure, but cannot verify the decrypted values or SOPS MAC. The Secret
check does not scan arbitrary strings for credentials. Helm rendering is
offline with respect to the cluster; external values, live cluster
compatibility, chart reconciliation, and the bundled K3s Traefik chart are not
tested.

Renovate is configured to propose updates to Actions, charts, container images,
and CI dependencies. Install the [Renovate GitHub App](https://github.com/apps/renovate)
for this repository to enable those PRs. Generated Flux bootstrap manifests
are excluded; update them using the cluster's Flux bootstrap process. Updates
to Kubernetes may also require updating the pinned Kubernetes schema revision.
When updating Helm, kubeconform, or actionlint, verify and update their pinned
Linux archive checksums in the same PR.

## CloudNativePG

The `cloudnative-pg` Flux Kustomization waits for the operator Deployment.
Future Flux Kustomizations containing CloudNativePG resources must include:

```yaml
spec:
  dependsOn:
    - name: cloudnative-pg
```

The operator does not create PostgreSQL clusters or back up their data.

## OpenEBS LVM

The OpenEBS controller and node driver run only on nodes with the
`node-role.kubernetes.io/etcd=true` label. Each intended storage node needs a
prepared `vg_k3s_openebs` volume group. OpenEBS LVM volumes are node-local;
they are not replicated or backed up by OpenEBS.

## Monitoring

Flux creates the monitoring namespace before trust-manager, then reconciles the
stack before the monitoring components so that the Prometheus Operator CRDs
exist before their PodMonitors and rules are applied. The stack depends on
node labels, OpenEBS, cert-manager and trust-manager. Prometheus runs on a node
labeled `monitoring-storage=true`.

trust-manager creates a Role in each of its target namespaces, so every entry in
`app.targetNamespaces` needs a namespace Kustomization listed in the
`trust-manager` `dependsOn`.

The single Prometheus replica mounts the `prometheus-monitoring-db` OpenEBS PVC
at `/prometheus` using an operator container override. The `emptyDir` in the
storage specification is an unused operator-generated volume, not the TSDB
storage. Do not increase the replica count while sharing this ReadWriteOnce
claim. Ensure the labeled node has a prepared OpenEBS volume group.

The Grafana LDAP bind password and SNMP exporter credentials are SOPS-encrypted.
Grafana currently connects to LDAP without transport encryption; enable
STARTTLS or LDAPS when the directory server supports it. Alertmanager currently
uses the chart's null receiver and does not deliver notifications.

### SeaweedFS

[infrastructure/monitoring/seaweedfs](infrastructure/monitoring/seaweedfs)
scrapes the native SeaweedFS metrics (master, volume, filer and S3) and the
OpenEBS LVM node plugin, and adds alerts for availability, slot exhaustion, disk
and volume group capacity, and errors. Grafana has two dashboards in the
Infrastructure folder:

- **SeaweedFS Overview**: health, total/used/available volume slots, usage per
  PVC, slot expansion planning and logs.
- **SeaweedFS Upstream Details**: the dashboard shipped with the SeaweedFS Helm
  chart. S3 and vector panels stay empty while those features are unused. Update
  it from the matching chart version when upgrading SeaweedFS.

Alerts are visible in Prometheus, Alertmanager and Grafana only.

### Logging

The `monitoring` Flux Kustomization also deploys logging:

- Loki ([helmchart-loki.yaml](infrastructure/monitoring/helmchart-loki.yaml)) as
  a single pod on the `monitoring-storage=true` node, storing data on the 20 GiB
  `loki-data` OpenEBS PVC with 30-day retention.
- Grafana Alloy
  ([helmchart-alloy.yaml](infrastructure/monitoring/helmchart-alloy.yaml)) on
  every node, collecting pod logs, the systemd journal and the Ubuntu package,
  unattended-upgrades and cloud-init logs.
- The `Loki` Grafana data source. Query it in **Explore**, for example
  `{job="node/journal", unit="k3s.service"}` or `{namespace="monitoring"}`.

Retention is time-based only: a high log volume can fill the volume before 30
days. Watch its usage; the PVC can be expanded. The volume is node-local and
not backed up. Loki has no authentication inside the cluster, and logs can
contain sensitive data.

Verify after Flux reconciliation:

```sh
kubectl -n monitoring get statefulset/loki daemonset/alloy pvc/loki-data
kubectl -n monitoring get pod -l app.kubernetes.io/name=loki -o wide
```

### Private target submodule

Scrape targets and target-specific rules live in the private
`MyDOME-RO/k3s-monitoring-targets` repository, checked out as
`infrastructure/monitoring/prometheus_targets`. Keep hostnames from that
repository out of this public one. It is applied with the monitoring
components; Prometheus waits for its target ConfigMap before starting.

- Clone with `git clone --recurse-submodules`, or run
  `git submodule update --init` in an existing checkout.
- Flux sets `recurseSubmodules: true`, so the identity in the `flux-system`
  Secret needs read access to both repositories (a GitHub deploy key cannot be
  shared between them).
- To change targets, push to the private repository first, then update the
  submodule commit here through a pull request. Add new target files to the
  private `kustomization.yaml`.
- CI has no access to the private repository and replaces it with a placeholder.
  Run `kubectl kustomize infrastructure/monitoring` locally to check changes.

## Home Assistant

Integration credentials, such as the evohome (Honeywell Total Connect Comfort)
login, never go in `configuration.yaml`. Add them to `secrets.yaml` inside
`applications/smarthome/home-assistant-credentials.sops.yaml`
(`sops edit <file>`), reference them with `!secret`, and bump
`mydome.ro/config-revision` in the Deployment so the pod restarts.

Home Assistant keeps its HTTP settings on its data volume, not in
`configuration.yaml`. On a new or wiped volume, the ingress returns HTTP 400
until the proxy is trusted:

1. Run `kubectl -n smarthome port-forward deploy/home-assistant 8123:8123` and
   open `http://localhost:8123`.
2. Under **Settings** > **System** > **Network**, enable `X-Forwarded-For` and
   add the trusted proxy `10.42.0.0/16` (the pod network).
3. Confirm the change within five minutes, or Home Assistant reverts it.

The `traefik-vip` Service uses `externalTrafficPolicy: Local` to preserve
client IPs before Traefik adds `X-Forwarded-For`. Kube-vip's per-Service
election advertises the VIP only from a node with a local Traefik endpoint.
Keep both this policy and Home Assistant's forwarded-header trust enabled;
otherwise authentication logs may show node or proxy addresses instead of
the original client.

The **Additional CA** integration makes Home Assistant trust the MyDOME K3s
Root CA, mounted from the `mydome-root-ca` trust-manager Bundle into
`/config/additional_ca`. The integration itself is installed from the
Marketplace onto the data volume, so reinstall it on a new or wiped volume and
restart Home Assistant.

## AdGuard Home

Two replicas run in the `adguard-home` namespace:

- DNS: `172.16.11.111`, port 53 (UDP and TCP)
- UI: `https://adguard-home.k3s.mydome.ro`, user `adguard-home-admin`; the
  password is in `applications/adguard-home/adguard-credentials.sops.yaml`

Make changes in this UI only. It serves replica 0, and `adguard-home-sync`
copies its settings to replica 1 every minute.

`config/AdGuardHome.yaml` only seeds an empty volume. Later edits to that file,
or to the Secret, do not change an existing installation. To change the
password, update `password` and `password-hash` in the Secret, then the `users`
entry in `/opt/adguardhome/conf/AdGuardHome.yaml` on both replicas.

A nightly job archives replica 0 to
`nas.mydome.ro:/volume4/Backups/k3s-applications/adguard-home` for 14 days. If
replica 0's volume is lost, it starts with the seed defaults, which sync then
copies to replica 1. Scale `adguard-home-sync` to 0 (with the `adguard-home`
Flux Kustomization suspended) and restore the archive before resuming.

Monitoring is in `infrastructure/monitoring/adguard-home`: one exporter per
replica, alerts and the **AdGuard Home operations** Grafana dashboard.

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
sops edit infrastructure/controllers/cert-manager/pki/mydome-root-ca.sops.yaml  # edit
sops encrypt -i path/to/new-secret.sops.yaml                      # new file
```

A Kustomization that applies encrypted files needs
`spec.decryption: {provider: sops, secretRef: {name: sops-age}}`.

## Root CA

`infrastructure/controllers/cert-manager/pki/mydome-root-ca.sops.yaml` holds the MyDOME K3s
Root CA (ECDSA P-384, valid until 2046-12-17, `pathlen:1`). It was generated
outside the cluster, so a rebuilt cluster keeps the same root and clients keep
trusting it. cert-manager only uses it through the `mydome-root-issuer`
ClusterIssuer to sign the intermediates; it never renews the root itself.
The public certificate is `infrastructure/controllers/cert-manager/pki/mydome-root-ca.crt`
for distribution to clients.

Keep an offline copy of the age key (and Ansible vault password): losing both
the cluster and the key means losing the root CA.

## step-ca

[step-ca](infrastructure/step-ca/README.md) serves ACME at
`https://ca.k3s.mydome.ro/acme/acme/directory` and issues network-device
certificates. Its README explains how to get the provisioner passwords.

## Headlamp login

The chart's built-in `headlamp` ServiceAccount is bound to `cluster-admin`
(`clusterRoleBinding.create: true`). With `unsafeUseServiceAccountToken`, anyone
who can reach the Headlamp ingress has cluster-admin without logging in.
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
