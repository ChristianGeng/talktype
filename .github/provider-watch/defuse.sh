#!/usr/bin/env bash
# Copies stdin to stdout with GitHub's references defused, for text Claude
# wrote from pages on the web (issue and pull request titles and bodies,
# commit messages): an @mention pings no one, #123 links nothing, and a
# closing keyword ("Fixes #12", "closes https://…/issues/12") closes no
# issue when the pull request is merged. A zero-width space does it, so
# the text reads the same.
set -euo pipefail
zw=$(printf '\342\200\213')  # U+200B, zero-width space
sed -E \
  -e "s/@/@$zw/g" \
  -e "s/#([0-9])/#$zw\\1/g" \
  -e "s%\\b(close[sd]?|fix(e[sd])?|resolve[sd]?)(:?[[:space:]]+)(#|https?://|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#)%\\1$zw\\3\\4%Ig"
