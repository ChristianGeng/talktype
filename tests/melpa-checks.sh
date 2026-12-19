#!/usr/bin/env bash
# What MELPA checks of talktype.el (#223): package-lint, checkdoc, and a
# byte-compile with warnings as errors. Run from the repository root with
# the Emacs on PATH; package-lint comes from MELPA (installed once).
set -euo pipefail

cd "$(dirname "$0")/.."

# A package directory of this run's own, so two runs never install
# package-lint into the same place at once.
pkgdir=$(mktemp -d)
build=$(mktemp -d)
trap 'rm -rf "$pkgdir" "$build"' EXIT
export PKGDIR="$pkgdir"

emacs --batch -Q --eval "
(progn
  (require 'package)
  (setq package-user-dir (getenv \"PKGDIR\"))
  (add-to-list 'package-archives '(\"melpa\" . \"https://melpa.org/packages/\"))
  (package-initialize)
  (unless (package-installed-p 'package-lint)
    (package-refresh-contents)
    (package-install 'package-lint)))"

echo "== package-lint"
emacs --batch -Q \
  --eval "(progn (require 'package) (setq package-user-dir (getenv \"PKGDIR\")) (package-initialize) (require 'package-lint))" \
  -f package-lint-batch-and-exit talktype.el

echo "== checkdoc"
out=$(emacs --batch -Q --eval "(checkdoc-file \"talktype.el\")" 2>&1)
if [ -n "$out" ]; then
  echo "$out"
  exit 1
fi

echo "== byte-compile (warnings are errors)"
cp talktype.el "$build/"
emacs --batch -Q --eval "(setq byte-compile-error-on-warn t)" \
  -f batch-byte-compile "$build/talktype.el"

echo "MELPA checks passed ($(emacs --version | head -1))"
