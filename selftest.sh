#!/usr/bin/env bash
# Self-test: proves the M0 code and configuration are consistent. Names what failed.
set -uo pipefail
cd "$(dirname "$0")"
rc=0
if [ ! -x .venv/bin/python ]; then echo "FAIL  .venv missing; run ./install.sh"; exit 1; fi
echo "== orchestrator selftest (TaskSpec, Capability Matrix, hardware profiles, EXPLAIN)"
.venv/bin/python -m orchestrator selftest || rc=1
echo "== unit tests"
.venv/bin/python -m pytest -q tests || rc=1
echo "== compose file validates"
if [ -f .env ]; then
  docker compose --env-file .env -f docker/compose.yaml config -q && echo "ok    docker/compose.yaml" || { echo "FAIL  docker/compose.yaml does not validate"; rc=1; }
else
  echo "skip  no .env yet (run ./install.sh)"
fi
echo "== generated artefacts are current"
gen_check() {  # gen_check <command...> -- <file>
  local file="${@: -1}"; local cmd=("${@:1:$#-2}")
  local tmp; tmp=$(mktemp); .venv/bin/python -m orchestrator "${cmd[@]}" > "$tmp"
  if [ ! -f "$file" ]; then cp "$tmp" "$file"; echo "note  generated $file for the first time (commit it)"; fi
  if cmp -s "$tmp" "$file"; then echo "ok    $file"; else echo "FAIL  $file is stale; run: .venv/bin/python -m orchestrator ${cmd[*]} > $file"; rc=1; fi
  rm -f "$tmp"
}
gen_check schema -- schema/taskspec-v0.json
gen_check settings doc -- docs/SETTINGS.md
gen_check commands doc -- docs/COMMANDS.md
gen_check litellm-config -- docker/litellm/config.yaml
[ $rc -eq 0 ] && echo "ALL CHECKS PASSED" || echo "SOME CHECKS FAILED (see above)"
exit $rc
