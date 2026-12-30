#!/bin/sh
set -eu
umask 077

namespace=step-ca
statefulset=step-ca-step-certificates
pod=step-ca-step-certificates-0
source_dir=$1
directory=$2
temporary=
stopped=false

restart_ca() {
  kubectl -n "$namespace" scale "statefulset/$statefulset" \
    --current-replicas=0 --replicas=1 || return 1
  stopped=false
  kubectl -n "$namespace" rollout status "statefulset/$statefulset" --timeout=300s || return 1
}

cleanup() {
  result=$?
  trap - EXIT HUP INT TERM
  if [ "$stopped" = true ]; then
    if ! restart_ca; then
      echo "ERROR: could not restart step-ca; operator intervention required" >&2
      result=1
    fi
  fi
  if [ -n "$temporary" ] && [ -f "$temporary" ]; then
    rm -f "$temporary" || result=1
  fi
  exit "$result"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

mkdir -p "$directory"
chmod 700 "$directory"
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
temporary=$(mktemp "$directory/.step-ca-${timestamp}.partial.XXXXXX")
destination="$directory/step-ca-${timestamp}.tar.gz"
if [ -e "$destination" ]; then
  echo "ERROR: backup already exists: $destination" >&2
  exit 1
fi

kubectl -n "$namespace" scale "statefulset/$statefulset" \
  --current-replicas=1 --replicas=0
stopped=true
kubectl -n "$namespace" wait --for=delete "pod/$pod" --timeout=300s

initial_state=$(kubectl -n "$namespace" get "statefulset/$statefulset" \
  -o 'jsonpath={.metadata.generation}:{.spec.replicas}')
case "$initial_state" in
  *:0) ;;
  *)
    echo "ERROR: step-ca did not remain stopped; discarding backup" >&2
    exit 1
    ;;
esac
if [ ! -s "$source_dir/MANIFEST" ]; then
  echo "ERROR: Badger MANIFEST is missing or empty" >&2
  exit 1
fi
tar -C "$source_dir" -czf "$temporary" .
final_state=$(kubectl -n "$namespace" get "statefulset/$statefulset" \
  -o 'jsonpath={.metadata.generation}:{.spec.replicas}')
remaining=$(kubectl -n "$namespace" get "pod/$pod" --ignore-not-found -o name)
if [ "$initial_state" != "$final_state" ] || [ -n "$remaining" ]; then
  echo "ERROR: step-ca changed during the backup; discarding archive" >&2
  exit 1
fi

restart_ca
tar -tzf "$temporary" >/dev/null
tar -tzf "$temporary" | grep -Fx './MANIFEST' >/dev/null
mv "$temporary" "$destination"
temporary=
find "$directory" -maxdepth 1 -type f -name 'step-ca-*.tar.gz' -mmin +20160 -delete
echo "Database backup completed: $destination"
