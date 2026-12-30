#!/bin/sh
set -eu

if ! printf 'EHLO healthcheck.local\r\n' |
  nc -w 2 127.0.0.1 2500 | grep -q '^250[ -]'; then
  echo 'SMTP health check failed: no EHLO response' >&2
  exit 1
fi