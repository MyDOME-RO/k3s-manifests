# step-ca

Flux deploys [step-ca](https://smallstep.com/docs/step-ca/) (chart
`step-certificates` 1.30.1) into the `step-ca` namespace. It provides ACME and
issues certificates for network devices.

| | |
|---|---|
| URL | `https://ca.k3s.mydome.ro` |
| ACME directory | `https://ca.k3s.mydome.ro/acme/acme/directory` |
| Root CA | `https://certificates.k3s.mydome.ro/root-ca.pem` |
| Root SHA-256 | `197048200f3d0783da96d486ee47848dc20f2245981909c586062e188407e13d` |

Traefik passes TCP through, so step-ca terminates TLS itself. A route for
`ca.mydome.ro` also exists, but that name currently resolves to another server;
it reaches this CA only after its DNS record points to Traefik.

## Provisioners

| Name | Type | Validity | Password Secret (`step-ca` namespace) |
|---|---|---|---|
| `acme` | ACME | 24 hours | none |
| `network-devices` | JWK | up to 365 days | `step-ca-device-provisioner-password` |
| `Admin JWK` | JWK (admin `step`) | 24 hours | `step-ca-step-certificates-ca-password` |

Both passwords are CA-level credentials. Anyone holding the `network-devices`
password can issue a certificate for **any** name, and the admin password can
change the provisioners. The encrypted provisioner keys in
[configmap.yaml](configmap.yaml) are public by design (step-ca also serves them),
so their safety depends on the passwords staying long, random and secret.

## Getting a provisioner password

From the cluster, after Flux has reconciled:

```sh
# Device provisioner
kubectl -n step-ca get secret step-ca-device-provisioner-password \
  -o jsonpath='{.data.password}' | openssl base64 -d -A

# Admin provisioner
kubectl -n step-ca get secret step-ca-step-certificates-ca-password \
  -o jsonpath='{.data.password}' | openssl base64 -d -A
```

From Git, without cluster access, using the age key described in the
[repository README](../../README.md#secrets-sops--age). Run from the repository
root:

```sh
export SOPS_AGE_KEY_FILE="$PWD/.sops/age.agekey"

sops decrypt --extract '["data"]["password"]' \
  infrastructure/step-ca/device-provisioner-password.sops.yaml |
  openssl base64 -d -A

sops decrypt --extract '["data"]["password"]' \
  infrastructure/step-ca/ca-password.sops.yaml | openssl base64 -d -A
```

The commands print the password without a trailing newline. Avoid leaving it in
shell history, logs or unprotected files.

## Trusting the CA

Clients must trust the MyDOME K3s Root CA. Download it and compare its
fingerprint with the value above, which you can also reproduce from
[mydome-root-ca.crt](../controllers/cert-manager/pki/mydome-root-ca.crt):

```sh
curl -fsS http://certificates.k3s.mydome.ro/root-ca.pem -o root-ca.pem
openssl x509 -in root-ca.pem -noout -fingerprint -sha256
```

## ACME

Point any ACME client at the directory URL. step-ca must be able to resolve the
requested name and reach the client to validate it (port 80 for `http-01`).

```sh
step ca certificate host.k3s.mydome.ro host.crt host.key \
  --acme https://ca.k3s.mydome.ro/acme/acme/directory --root root-ca.pem
```

```sh
sudo REQUESTS_CA_BUNDLE="$PWD/root-ca.pem" certbot certonly --standalone \
  --server https://ca.k3s.mydome.ro/acme/acme/directory -d host.k3s.mydome.ro
```

ACME certificates last 24 hours, so the client must renew automatically, for
example every 8 hours. certbot's default schedule and renewal window are not
designed for this; check them.

## Network-device certificates

### Interactive script

The scripts live in the parent `MyDOME` repository, under `scripts/`; its
`scripts/README.md` has the full usage guide with examples. They need a
kubeconfig that can get the device password Secret, and default to `k3s.yaml`
at that repository's root. From the `MyDOME` root:

```sh
# Asks for the details
./scripts/issue-device-certificate.sh

# Or give them as options
./scripts/issue-device-certificate.sh \
  --cn switch.mydome.ro --san 192.0.2.10

# Or sign a request made on the device, so its key never leaves it
./scripts/issue-device-certificate.sh --csr device.csr
```

The script trusts only
[mydome-root-ca.crt](../controllers/cert-manager/pki/mydome-root-ca.crt), checks
that the CA is reachable before asking anything, and warns if a certificate
would outlive the intermediate CA. It can also write a PKCS#12 file and use RSA
or ECDSA keys.

Unless a CSR is given, it writes an **unencrypted** `device.key`, plus
`device.csr`, `device.crt` (leaf and intermediate) and `root-ca.crt`, into a new
private directory under `./certificates_tmp` by default. Git ignores that
directory name, but the key is still on disk: delete it once it is installed on
the device.

### Manual issuance

Fetch `root-ca.pem` as above, then, in a private directory outside Git:

```sh
umask 077
kubectl -n step-ca get secret step-ca-device-provisioner-password \
  -o jsonpath='{.data.password}' | openssl base64 -d -A > provisioner-password

step ca certificate switch.example.internal switch.crt switch.key \
  --ca-url https://ca.k3s.mydome.ro --root root-ca.pem \
  --provisioner network-devices \
  --provisioner-password-file provisioner-password \
  --san switch.example.internal --san 192.0.2.10 --not-after 8760h

rm provisioner-password
step certificate verify switch.crt --roots root-ca.pem \
  --host switch.example.internal
```

When using `--san`, include the primary name too. The default key is ECDSA
P-256; add `--kty RSA --size 2048` for devices that need RSA.

Reissue before expiry. step-ca revocation is passive: it blocks renewal, but
clients keep accepting the certificate until it expires.

## Intermediate CA

step-ca signs with cert-manager's `intermediate-ca-2-external`. The
`step-ca-pki-sync` CronJob ([pki-sync.sh](scripts/pki-sync.sh)) runs every
10 minutes, copies the certificate, key and root from
`cert-manager/intermediate-ca-2-secret` into the objects the chart mounts, and
restarts step-ca only if they changed. No key material is stored in Git or
copied by hand. Its service account can read only that Secret in
`cert-manager`; in `step-ca` it can also create ConfigMaps and Secrets.

On a new installation the pod waits until the first run, and restarts once on
the next run. To skip the wait, or after a certificate renewal:

```sh
kubectl -n step-ca create job --from=cronjob/step-ca-pki-sync pki-sync-manual
kubectl -n step-ca logs job/pki-sync-manual
kubectl -n step-ca delete job pki-sync-manual
```

## Changing provisioners or passwords

Provisioners are stored in the database. step-ca imports the `provisioners`
list in [configmap.yaml](configmap.yaml) only when the database is **empty**, so
later edits to that list do not change a running CA.

To change one, use the admin credentials, for example:

```sh
step ca provisioner update network-devices --x509-max-dur 4380h \
  --x509-default-dur 4380h --admin-subject step \
  --admin-provisioner "Admin JWK" \
  --ca-url https://ca.k3s.mydome.ro --root root-ca.pem
```

Mirror every change in `configmap.yaml` (and the matching SOPS Secret for a new
password), so that a rebuild produces the same CA. Editing only the Secret does
not change the password of an existing provisioner.

## Operations

```sh
kubectl -n step-ca get statefulset,pods,svc,pvc,cronjob
kubectl -n step-ca get ingressroutetcp
curl --cacert root-ca.pem https://ca.k3s.mydome.ro/health
```

The Badger database uses the 1Gi `step-ca-database` PVC on
`seaweedfs-storage`, which has a `Delete` reclaim policy. The namespace, PVC,
HelmChart, CA configuration and password Secrets are excluded from Flux pruning.

SeaweedFS is a FUSE filesystem. Its compatibility with BadgerDB for durability
and cross-node locking has not been established.

## Database backup

The `step-ca-backup` CronJob runs daily at 03:30 Europe/Bucharest. It scales
step-ca to zero, archives the closed database, starts the CA again, checks the
archive and keeps 14 days under
`nas.mydome.ro:/volume4/Backups/k3s-infrastructure/step-ca`. **Issuance and
renewal are unavailable during the backup.** The NAS export must be writable by
UID 1000 and GID 26.

Do not restart, upgrade or modify the CA while a backup is running. Node loss,
forced termination, a stuck NFS mount or an API failure can leave the CA
stopped. There is no dedicated backup alert. To investigate and recover:

```sh
kubectl -n step-ca get cronjob,job,pod
kubectl -n step-ca logs job/<backup-job-name>

# Only when no backup is running and the replica count is still 0
kubectl -n step-ca scale statefulset/step-ca-step-certificates \
  --current-replicas=0 --replicas=1
```

The archive contains only the database, including provisioners. The CA
certificates, keys and passwords are restored from Git through cert-manager and
SOPS. It is not encrypted, so restrict NAS access.

To test a restore, use a separate namespace, an empty PVC and an isolated CA,
never the production PVC. Extract the archive with UID/GID 1000 ownership,
start the CA, and check `/health`, the provisioner list and a test issuance.
