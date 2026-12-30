#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
healthcheck="$root/applications/adguard-home/scripts/healthcheck.sh"
tmpdir=$(mktemp -d /tmp/adguard-healthcheck.XXXXXX)
server_pid=
udp_pid=
tcp_pid=

cleanup() {
  for pid in "$server_pid" "$udp_pid" "$tcp_pid"; do
    if [ -n "$pid" ]; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
  rm -rf "$tmpdir"
}
trap cleanup EXIT

cat > "$tmpdir/AdGuardHome.yaml" <<'EOF'
schema_version: 32
http:
  address: 127.0.0.1:8080
dns:
  bind_hosts:
    - 127.0.0.1
  port: 5353
  upstream_dns:
    - 127.0.0.1:9
EOF

/opt/adguardhome/AdGuardHome -c "$tmpdir/AdGuardHome.yaml" -w "$tmpdir" --no-check-update >"$tmpdir/server.log" 2>&1 &
server_pid=$!
ready=false
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if nslookup -type=A -timeout=1 -retry=1 -port=5353 healthcheck.adguardhome.test. 127.0.0.1 >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 1
done
if [ "$ready" != true ]; then
  echo 'AdGuard test server did not start' >&2
  cat "$tmpdir/server.log" >&2
  exit 1
fi

if nslookup -type=A -timeout=1 -retry=1 -port=9 example.org 127.0.0.1 >/dev/null 2>&1; then
  echo 'Test upstream unexpectedly answered' >&2
  exit 1
fi
sh "$healthcheck"
kill "$server_pid"
wait "$server_pid" || true
server_pid=

if sh "$healthcheck"; then
  echo 'Health check succeeded without a DNS server' >&2
  exit 1
fi

printf 'not a DNS response' | nc -u -l -p 5353 -w 10 >/dev/null &
udp_pid=$!
sleep 1
if sh "$healthcheck"; then
  echo 'Health check accepted a malformed UDP response' >&2
  exit 1
fi
wait "$udp_pid" || true
udp_pid=

printf '\112\061\201\200\000\001\000\000\000\000\000\000\013healthcheck\013adguardhome\004test\000\000\001\000\001' |
  nc -u -l -p 5353 -w 10 >/dev/null &
udp_pid=$!
nc -l -p 5353 -w 10 </dev/null >/dev/null &
tcp_pid=$!
sleep 1
if sh "$healthcheck"; then
  echo 'Health check accepted a TCP listener without a DNS response' >&2
  exit 1
fi
wait "$udp_pid" || true
udp_pid=
wait "$tcp_pid" || true
tcp_pid=

printf '\112\061\201\200\000\001\000\000\000\000\000\000\013healthcheck\013adguardhome\004test\000\000\001\000\001' |
  nc -u -l -p 5353 -w 10 >/dev/null &
udp_pid=$!
printf 'not a DNS response' | nc -l -p 5353 -w 10 >/dev/null &
tcp_pid=$!
sleep 1
if sh "$healthcheck"; then
  echo 'Health check accepted a malformed TCP response' >&2
  exit 1
fi
wait "$udp_pid" || true
udp_pid=
wait "$tcp_pid" || true
tcp_pid=

/opt/adguardhome/AdGuardHome -c "$tmpdir/AdGuardHome.yaml" -w "$tmpdir" --no-check-update >"$tmpdir/server.log" 2>&1 &
server_pid=$!
sleep 3
sh "$healthcheck"

echo 'AdGuard DNS health check tests passed'
