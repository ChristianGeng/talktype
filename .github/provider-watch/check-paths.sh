#!/usr/bin/env bash
# Refuses a staged change that touches a path its job may not change.
#
#   bash .github/provider-watch/check-paths.sh prices|implement
#
# provider-watch.yml runs it twice: in the job where Claude made the change
# (read-only token), and again in the job that pushes it, from a fresh
# checkout of the workflow's own commit, before anything is committed.
# Claude's change comes from pages on the web, so it never reaches the
# workflows, pyproject.toml or anything outside these paths, and never
# adds a link, a submodule or an executable.
set -euo pipefail

case "${1:-}" in
  prices)
    allowed='^(talktype/capabilities\.py|README\.md|docs/[A-Za-z0-9_-]+\.md|tests/test_[a-z0-9_]+\.py)$'
    ;;
  implement)
    allowed='^(talktype/[a-z0-9_]+\.py|tests/(test_[a-z0-9_]+|conftest)\.py|README\.md|CLAUDE\.md|docs/[A-Za-z0-9_-]+\.md)$'
    ;;
  *)
    echo "usage: $0 prices|implement" >&2
    exit 2
    ;;
esac

bad=0
while IFS= read -r -d '' path; do
  if ! [[ $path =~ $allowed ]]; then
    # %q: a path can't start a line of its own (a workflow command).
    printf '::error::%s may not change %q\n' "$1" "$path"
    bad=1
  fi
done < <(git diff --cached --name-only --no-renames -z)

if git diff --cached --summary | grep -qE '(mode|=>) (120000|160000|100755) '; then
  echo "::error::$1 may not add links, submodules or executables"
  bad=1
fi
exit "$bad"
