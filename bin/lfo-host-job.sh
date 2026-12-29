#!/usr/bin/env bash
# One job of the web page's host runner (orchestrator/hostrun.py), started by systemd-run as its own user unit:
#   lfo-host-job.sh EXIT_FILE ./lfo ARGS...
# Runs the command, prints what it runs first, and records its exit code in EXIT_FILE (143 when stopped). The arguments
# arrive as separate words and are passed on as "$@": nothing here is parsed by a shell.
set -u
exit_file="$1"; shift
printf '$ lfo'; printf ' %q' "${@:2}"; printf '\n'
"$@" &
child=$!
# systemctl stop sends TERM to the whole unit; wait for the command's own exit status rather than dying first
trap 'kill -TERM "$child" 2>/dev/null' TERM INT
wait "$child"; rc=$?
if kill -0 "$child" 2>/dev/null; then wait "$child"; rc=$?; fi
printf '%s\n' "$rc" > "$exit_file.tmp" && mv "$exit_file.tmp" "$exit_file"
printf '[exit %s]\n' "$rc"
exit "$rc"
