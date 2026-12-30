#!/bin/sh
set -eu
umask 077

directory=/backup/k3s-applications/adguard-home
config=/source/conf/AdGuardHome.yaml
filters=/source/work/data/userfilters
mkdir -p "$directory"
test -s "$config" || { echo "AdGuard configuration is missing or empty" >&2; exit 1; }

scratch=$(mktemp -d /scratch/adguard-backup.XXXXXXXX)
temporary=
cleanup() {
    if [ -n "$temporary" ]; then
        rm -f "$temporary"
    fi
    rm -rf "$scratch"
}
trap cleanup EXIT

mkdir -p "$scratch/conf" "$scratch/work/data"
cp "$config" "$scratch/conf/AdGuardHome.yaml"
if [ -d "$filters" ]; then
    if [ -n "$(find "$filters" ! -type d ! -type f -print -quit)" ]; then
        echo "Custom filters contain unsupported non-regular files" >&2
        exit 1
    fi
    cp -R "$filters" "$scratch/work/data/userfilters"
fi

/opt/adguardhome/AdGuardHome --check-config \
    -c "$scratch/conf/AdGuardHome.yaml" -w "$scratch/work"
cmp -s "$config" "$scratch/conf/AdGuardHome.yaml" || {
    echo "Configuration changed during backup; retry" >&2
    exit 1
}
if [ -d "$filters" ]; then
    diff -qr "$filters" "$scratch/work/data/userfilters" >/dev/null || {
        echo "Custom filters changed during backup; retry" >&2
        exit 1
    }
elif [ -e "$scratch/work/data/userfilters" ]; then
    echo "Custom filters changed during backup; retry" >&2
    exit 1
fi

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
temporary=$(mktemp "$directory/.adguard-${timestamp}.partial.XXXXXX")
tar -czf "$temporary" -C "$scratch" conf work
tar -tzf "$temporary" >/dev/null
sync "$temporary"
destination="$directory/adguard-${timestamp}.tar.gz"
if [ -e "$destination" ]; then
    echo "Backup already exists: $destination" >&2
    exit 1
fi
mv "$temporary" "$destination"
temporary=
find "$directory" -maxdepth 1 -type f -name 'adguard-*.tar.gz' -mmin +20160 -delete
echo "AdGuard backup completed: $destination"
