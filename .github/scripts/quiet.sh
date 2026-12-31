#!/usr/bin/env bash
# quiet.sh <label> <command...>: runs it without showing its output, since these logs are public and
# the code is not. When it fails the output is left encrypted in ./logs (key: LOG_KEY):
#   openssl enc -d -aes-256-cbc -pbkdf2 -pass file:<key file> -in <label>.enc
set -uo pipefail
label="$1"; shift
root="$GITHUB_WORKSPACE/logs"; mkdir -p "$root"
plain="$(mktemp)"; key="$LOG_KEY"
echo "$label ..."
start=$SECONDS
env -u LOG_KEY "$@" > "$plain" 2>&1; code=$?
if [ $code -eq 0 ]; then echo "$label: done in $((SECONDS - start)) s"; else
  gzip -c "$plain" | LOG_KEY="$key" openssl enc -aes-256-cbc -pbkdf2 -pass env:LOG_KEY -out "$root/$label.enc"
  echo "::error::$label failed ($code); its output is in the encrypted artifact"
fi
rm -f "$plain"
exit $code
