#!/bin/sh
# Copy the cert-manager intermediate into the objects the step-ca chart mounts,
# and roll the CA only when they changed.
set -eu
umask 077

source_namespace=cert-manager
source_secret=intermediate-ca-2-secret
namespace=step-ca
statefulset=step-ca-step-certificates
manager=step-ca-pki-sync
annotation=mydome.ro/pki-checksum

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

# A single read keeps the certificate, key and root consistent with each other.
kubectl -n "$source_namespace" get secret "$source_secret" \
  -o 'go-template={{index .data "tls.crt"}} {{index .data "tls.key"}} {{index .data "ca.crt"}}' \
  > "$work/source"
# kubectl prints no trailing newline, so read reports EOF even on success.
read -r certificate key root < "$work/source" || true

decode() {
  printf '%s' "$1" | base64 -d > "$work/$2"
  if ! grep -q -- '-----BEGIN ' "$work/$2"; then
    echo "ERROR: $source_secret has no PEM data for $2" >&2
    exit 1
  fi
}
decode "$certificate" intermediate_ca.crt
decode "$key" intermediate_ca_key
decode "$root" root_ca.crt

apply() {
  kubectl apply --server-side --force-conflicts --field-manager="$manager" -f "$1"
}
kubectl -n "$namespace" create configmap "$statefulset-certs" \
  --from-file="$work/intermediate_ca.crt" --from-file="$work/root_ca.crt" \
  --dry-run=client -o yaml > "$work/certs.yaml"
kubectl -n "$namespace" create secret generic "$statefulset-secrets" \
  --from-file="$work/intermediate_ca_key" \
  --dry-run=client -o yaml > "$work/secrets.yaml"
apply "$work/certs.yaml"
apply "$work/secrets.yaml"

# The chart does not restart step-ca when these objects change.
checksum=$(cat "$work/intermediate_ca.crt" "$work/intermediate_ca_key" "$work/root_ca.crt" |
  sha256sum | cut -d ' ' -f 1)
existing=$(kubectl -n "$namespace" get statefulset "$statefulset" --ignore-not-found -o name)
if [ -z "$existing" ]; then
  echo "StatefulSet $statefulset does not exist yet"
  exit 0
fi
current=$(kubectl -n "$namespace" get statefulset "$statefulset" \
  -o "go-template={{with .spec.template.metadata.annotations}}{{index . \"$annotation\"}}{{end}}")
if [ "$current" != "$checksum" ]; then
  kubectl -n "$namespace" patch statefulset "$statefulset" --type=merge -p \
    "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"$annotation\":\"$checksum\"}}}}}"
fi
