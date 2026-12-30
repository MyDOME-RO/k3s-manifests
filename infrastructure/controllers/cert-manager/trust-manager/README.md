# PostgreSQL public CA distribution

The cert-manager trust-manager chart runs in `cert-manager` and uses
`postgresql` as its trust namespace. The `postgresql-ca` Bundle reads the
public CA certificate from the CloudNativePG-managed `postgres-db-ca` Secret
and the root CA from the `ca.crt` key of the cert-manager-managed
`postgresql-intermediate-ca` Secret. It writes the trust bundle to ConfigMaps
in `postgresql`, `semaphore`, `vaultwarden` and `smarthome`. A new target
namespace must be added to both the Bundle selector and the chart's
`app.targetNamespaces`. It does not publish either private key.
These two roots overlap while the server certificate is migrated. The chart
also needs ConfigMap access in its release namespace.

The chart grants trust-manager **read access to all Secrets in the
`postgresql` namespace**, including the CA private key and database
credentials. Restrict access to the controller and Bundle resources; anyone
who can change a Bundle can select other source Secrets. Secret targets are
disabled. The target ConfigMap contains only public trust material, but
unauthorized changes to it or to the Bundle could compromise TLS verification.

cert-manager manages a PostgreSQL intermediate issued by the MyDOME root and
the PostgreSQL server certificate. CloudNativePG uses that server certificate
and continues to manage its own client/replication certificates. cert-manager
does not automatically reissue
the server certificate when the issuer changes; plan intermediate rotation
and verify the complete chain and certificate expiry.

Trust-manager watches its sources; Kubernetes updates projected files
asynchronously. An immediate root replacement does not guarantee uninterrupted
connections. Before root/key rotation, distribute a bundle containing both old
and new public roots, confirm projection in every client, and reissue and
verify the full certificate chain before removing old trust. Do not copy
private keys into a Bundle. Test the complete rollover before relying on it;
automatic distribution alone is not an overlap mechanism. Existing connections
can survive until reconnection and should be tested separately.

```sh
kubectl -n flux-gitlab get kustomizations trust-manager postgresql-trust
kubectl -n postgresql get certificates,issuers
kubectl -n cert-manager rollout status deployment/trust-manager
kubectl get bundle postgresql-ca
kubectl -n vaultwarden get configmap postgresql-ca
```
