#!/usr/bin/env bash
# Runs one scheduled orchestrator job inside the control plane and reports through the drive's job-status mechanism.
# Usage: bin/lfo-nightly-job.sh stats-refresh | canary | mode-refresh | learn | weekly-report | advise   (called by the systemd user timers installed by install.sh --timers)
# mode-refresh runs every 15 minutes and re-applies the lane limits for the current day or night mode (`lfo setup`);
# the others are nightly `lfo jobs run` calls.
set -uo pipefail
JOB="${1:?job name: stats-refresh, canary or mode-refresh}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OPS="${LFO_OPS_DIR:-/opt/projects/ops}"
LOG="$OPS/logs/lfo-$JOB.log"; mkdir -p "$OPS/logs"
if [ -f "$OPS/lib/jobstatus.sh" ]; then . "$OPS/lib/jobstatus.sh"; else job_status() { echo "job_status $*"; }; fi
# mode-refresh also brings library mode back to normal once Ollama has been idle (`lfo gpu-mode refresh`). That part runs
# on the host whatever the stack's state, because it needs the Docker CLI; a failure there is a failure of the job.
if [ "$JOB" = "mode-refresh" ]; then
  if gm=$("$ROOT/lfo" gpu-mode refresh 2>&1); then
    echo "=== $(date '+%Y-%m-%d %H:%M:%S') gpu-mode refresh: $gm" >> "$LOG"
  else
    { echo "=== $(date '+%Y-%m-%d %H:%M:%S') gpu-mode refresh FAIL"; echo "$gm"; } >> "$LOG"
    job_status "lfo-$JOB" fail "gpu-mode refresh: $(echo "$gm" | tail -1 | cut -c1-100)"; exit 1
  fi
fi
# A deliberately stopped stack is not a failure of a 15-minute job (it would nag at every login); the nightly jobs
# still fail loudly if the stack is down when they run.
if [ "$JOB" = "mode-refresh" ] && ! docker compose --env-file "$ROOT/.env" -f "$ROOT/docker/compose.yaml" ps --status running --format '{{.Service}}' 2>/dev/null | grep -qx control-plane; then
  job_status "lfo-$JOB" ok "skipped: control plane not running"; exit 0
fi
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') lfo-$JOB start"
  if [ "$JOB" = "mode-refresh" ]; then cmd=("$ROOT/lfo" setup); else cmd=("$ROOT/lfo" jobs run "$JOB"); fi
  if out=$("${cmd[@]}" 2>&1); then
    echo "$out"; job_status "lfo-$JOB" ok "$(echo "$out" | tail -1 | cut -c1-120)"; echo "=== ok"
  else
    echo "$out"; job_status "lfo-$JOB" fail "$(echo "$out" | tail -1 | cut -c1-120)"; echo "=== FAIL"; exit 1
  fi
} >> "$LOG" 2>&1
