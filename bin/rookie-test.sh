#!/usr/bin/env bash
# rookie-test.sh - the deployability bar (/opt/projects/CLAUDE.md §3), run mechanically on a clean clone.
#
# Usage: bin/rookie-test.sh [--keep] REPO     REPO is a path or URL git can clone (e.g. a release built by `lfo release build`).
#
# What it proves: a fresh clone, installed by its own install.sh in an empty home folder with no .env, no .venv and
# none of this machine's host configuration, passes its own self-test. What it cannot prove: that a person can follow
# the documents without asking a question. That half is a human reading docs/USER_GUIDE.md part 2 on another machine.
# It never pushes and never touches the source; the work folder is a new temporary folder, removed at the end
# unless --keep is given.
set -uo pipefail
KEEP=0; [ "${1:-}" = "--keep" ] && { KEEP=1; shift; }
SRC="${1:?usage: bin/rookie-test.sh [--keep] REPO}"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/lfo-rookie.XXXXXX")
LOG="$WORK/rookie.log"
rc=0
say() { echo "$*" | tee -a "$LOG"; }
finish() {
  [ $rc -eq 0 ] && say "ROOKIE TEST PASSED" || say "ROOKIE TEST FAILED (log: $LOG)"
  if [ $KEEP -eq 0 ] && [ $rc -eq 0 ]; then rm -rf "$WORK"; else echo "work folder kept: $WORK"; fi
  exit $rc
}

say "== clone $SRC"
git clone -q "$SRC" "$WORK/clone" >>"$LOG" 2>&1 || { say "FAIL  git clone failed"; rc=1; finish; }
cd "$WORK/clone"

say "== the four documents and a licence"
for f in README.md docs/ARCHITECTURE.md docs/USER_GUIDE.md HANDOVER.md install.sh selftest.sh .env.example; do
  [ -f "$f" ] && say "ok    $f" || { say "FAIL  $f missing"; rc=1; }
done
[ -f LICENSE ] && say "ok    LICENSE" || say "note  no LICENSE (required before any internet remote)"
if grep -qE '\{\{[A-Z_]+\}\}|^>>>' LICENSE 2>/dev/null; then say "FAIL  LICENSE has unfilled placeholders"; rc=1; fi

say "== nothing that belongs to one machine is tracked"
if git ls-files --error-unmatch .env >/dev/null 2>&1; then say "FAIL  .env is tracked"; rc=1; else say "ok    .env not tracked"; fi
paths=$(git grep -l -I -E "/home/$(id -un)|/opt/projects" 2>/dev/null || true)
if [ -n "$paths" ]; then say "note  machine paths in tracked files (fine for the development repo, not for a release):"; echo "$paths" | sed 's/^/        /' | tee -a "$LOG"; fi

say "== install.sh in an empty home folder (downloads dependencies; takes a few minutes)"
mkdir -p "$WORK/home"
if env -i HOME="$WORK/home" PATH="/usr/local/bin:/usr/bin:/bin" LANG=C.UTF-8 ./install.sh >>"$LOG" 2>&1; then
  say "ok    install.sh and its self-test passed"
else
  say "FAIL  install.sh or the self-test failed; the last lines:"; tail -25 "$LOG"; rc=1
fi
[ -f .env ] && say "ok    install.sh created .env" || { say "FAIL  install.sh did not create .env"; rc=1; }
finish
