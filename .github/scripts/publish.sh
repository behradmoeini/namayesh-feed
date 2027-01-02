#!/usr/bin/env bash
# publish.sh: commits and pushes the files the apps read, if any of them changed.
set -euo pipefail
git add -A catalog.json state.json live.json second.json second_titles.json missing_fa.json \
  books.json books_state.json books covers t details_state.json episode_ids.json \
  roku_search.json search_state.json rp
# The identity for the commit and for the rebase below (someone may have pushed meanwhile).
git config user.name "catalogue bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git diff --cached --quiet || git commit -q -m "Catalogue $(date -u +%Y-%m-%dT%H:%MZ)"
# Also what an earlier step committed but could not push.
if [ "$(git rev-list --count '@{u}..HEAD')" = "0" ]; then echo "No change"; exit 0; fi
git pull -q --rebase || { git rebase --abort 2>/dev/null || true; exit 1; }
git push -q
