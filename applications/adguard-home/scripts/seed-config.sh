#!/bin/sh
set -eu
umask 077

data=${DATA_DIR:-/data}
config=$data/conf/AdGuardHome.yaml
mkdir -p "$data/conf" "$data/work"

if [ -s "$config" ]; then
    echo "Keeping existing AdGuard configuration"
    exit 0
fi

hash=$(cat "${HASH_FILE:-/credentials/password-hash}")
case "$hash" in
    '$2'*) ;;
    *) echo "password-hash is not a bcrypt hash" >&2; exit 1 ;;
esac
sed "s|__PASSWORD_HASH__|'$hash'|" "${TEMPLATE:-/seed/AdGuardHome.yaml}" > "$config.tmp"
mv "$config.tmp" "$config"
echo "Seeded initial AdGuard configuration"
