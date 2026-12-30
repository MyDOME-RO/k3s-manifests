#!/bin/sh
set -eu

# Pinned AdGuard returns a NOERROR/NODATA response for this reserved name.
expected=4a31818000010000000000000b6865616c7468636865636b0b61646775617264686f6d6504746573740000010001

query() {
  if [ "$1" = tcp ]; then
    printf '\000\056'
  fi
  printf '\112\061\001\000\000\001\000\000\000\000\000\000\013healthcheck\013adguardhome\004test\000\000\001\000\001'
}

for protocol in udp tcp; do
  if [ "$protocol" = udp ]; then
    response=$(query "$protocol" | nc -u -w 2 127.0.0.1 5353 | od -An -v -tx1 | tr -d ' \n')
    wanted=$expected
  else
    response=$(query "$protocol" | nc -w 2 127.0.0.1 5353 | od -An -v -tx1 | tr -d ' \n')
    wanted=002e$expected
  fi
  if [ "$response" != "$wanted" ]; then
    echo "AdGuard DNS health check failed over $protocol" >&2
    exit 1
  fi
done
