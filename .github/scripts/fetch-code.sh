#!/usr/bin/env bash
# fetch-code.sh <ref>: checks the app's private code out into ./code with a read-only key, which is
# gone again before anything of the code runs. Needs CODE_KEY and CODE_REPO; BASE is optional.
set -euo pipefail
ref="$1"; keys="$(mktemp -d)"
trap 'rm -rf "${keys:?}"' EXIT
( umask 077; printf '%s\n' "$CODE_KEY" > "$keys/code" )
curl -fsS https://api.github.com/meta | jq -r '.ssh_keys[] | "github.com " + .' > "$keys/hosts"
export GIT_SSH_COMMAND="ssh -i $keys/code -o IdentitiesOnly=yes -o UserKnownHostsFile=$keys/hosts"
git init -q code
cd code
git remote add origin "git@github.com:$CODE_REPO.git"
git fetch -q --depth=1 origin "$ref"
git checkout -q --detach FETCH_HEAD
if [ -n "${BASE:-}" ]; then git fetch -q --depth=1 origin "$BASE" || echo "The published commit is not there"; fi
