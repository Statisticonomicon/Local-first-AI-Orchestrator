#!/usr/bin/env bash
# Local-First Orchestrator: idempotent install. Safe to re-run after an update.
# What it does: checks prerequisites by binary name, creates .venv and installs
# requirements into it, creates .env from .env.example with generated secrets if
# .env is missing, and runs the self-test. It does not start containers.
set -euo pipefail
cd "$(dirname "$0")"

need() { command -v "$1" >/dev/null 2>&1 || { echo "MISSING: $1. Install it first ($2)." >&2; exit 1; }; }
need python3 "apt install python3 python3-venv"
# the code uses Python 3.12 syntax; an older python3 would fail later with a SyntaxError in the self-test
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || {
  echo "MISSING: Python 3.12 or newer (found $(python3 --version 2>&1)). Ubuntu 24.04 ships 3.12; elsewhere install python3.12 and python3.12-venv and make it python3." >&2; exit 1; }
need docker "https://docs.docker.com/engine/install/ubuntu/"
docker compose version >/dev/null 2>&1 || { echo "MISSING: docker compose plugin (apt install docker-compose-plugin)." >&2; exit 1; }
if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "note: nvidia-smi not found; local GPU tiers will be unavailable (a profile with C2 only still works)."
fi

if [ ! -d .venv ]; then
  python3 -m venv .venv || { echo "python3 -m venv failed; on Ubuntu run: sudo apt install python3-venv" >&2; exit 1; }
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

gen() { python3 -c 'import secrets; print(secrets.token_hex(24))'; }
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(gen)/" .env
  sed -i "s/^LITELLM_MASTER_KEY=.*/LITELLM_MASTER_KEY=sk-$(gen)/" .env
  sed -i "s/^WEBUI_SECRET_KEY=.*/WEBUI_SECRET_KEY=$(gen)/" .env
  sed -i "s/^GRAFANA_ADMIN_PASSWORD=.*/GRAFANA_ADMIN_PASSWORD=$(gen)/" .env
  sed -i "s/^LANGFUSE_SALT=.*/LANGFUSE_SALT=$(gen)/" .env
  sed -i "s/^LANGFUSE_ENCRYPTION_KEY=.*/LANGFUSE_ENCRYPTION_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')/" .env
  sed -i "s/^LANGFUSE_NEXTAUTH_SECRET=.*/LANGFUSE_NEXTAUTH_SECRET=$(gen)/" .env
  sed -i "s/^LANGFUSE_PUBLIC_KEY=.*/LANGFUSE_PUBLIC_KEY=pk-lf-$(gen)/" .env
  sed -i "s/^LANGFUSE_SECRET_KEY=.*/LANGFUSE_SECRET_KEY=sk-lf-$(gen)/" .env
  sed -i "s/^LANGFUSE_INIT_USER_PASSWORD=.*/LANGFUSE_INIT_USER_PASSWORD=$(gen)/" .env
  sed -i "s/^CLICKHOUSE_PASSWORD=.*/CLICKHOUSE_PASSWORD=$(gen)/" .env
  sed -i "s/^MINIO_ROOT_PASSWORD=.*/MINIO_ROOT_PASSWORD=$(gen)/" .env
  sed -i "s/^REDIS_AUTH=.*/REDIS_AUTH=$(gen)/" .env
  sed -i "s/^LFO_API_TOKEN=.*/LFO_API_TOKEN=$(gen)/" .env
  sed -i "s/^LFO_UID=.*/LFO_UID=$(id -u)/; s/^LFO_GID=.*/LFO_GID=$(id -g)/" .env
  sed -i "s/^WEBUI_ADMIN_PASSWORD=.*/WEBUI_ADMIN_PASSWORD=$(gen)/" .env
  host_tz=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo UTC)
  sed -i "s#^LFO_TIMEZONE=.*#LFO_TIMEZONE=${host_tz}#" .env
  sed -i "s/^LFO_WEB_PASSWORD=.*/LFO_WEB_PASSWORD=$(gen)/; s/^LFO_WEB_SECRET=.*/LFO_WEB_SECRET=$(gen)$(gen)/" .env
  echo "created .env from .env.example with generated secrets (edit HARDWARE_PROFILE and BIND_ADDR if needed)"
else
  echo ".env exists; left unchanged"
fi

# The web container mounts runs/ writable on its own; a folder Docker creates for a mount is root-owned, so create it here.
mkdir -p runs/host-queue runs/host-jobs

# The containers mount ~/.codex (Codex login for the OpenAI subscription route). Docker would create a missing folder
# as root, which a later `codex login` on the host could not write into, so create it here as the user. Empty is fine.
mkdir -p "$HOME/.codex"
# Ollama (GPU mode library) runs as the user and writes docker/data/ollama; a folder Docker creates is root-owned.
if ! mkdir -p docker/data/ollama 2>/dev/null || [ ! -w docker/data/ollama ]; then
  echo "note: docker/data/ollama is not writable by you (docker/data was created by Docker as root). Before library mode run:"
  echo "  docker run --rm --entrypoint chown -v \"\$PWD/docker/data:/d\" ollama/ollama:0.17.4 \$(id -u):\$(id -g) /d/ollama"
fi

if [ "${1:-}" = "--timers" ]; then
  # Nightly jobs as systemd user timers (drive standards, section 3): rendered from systemd/*.in with this folder's path.
  mkdir -p ~/.config/systemd/user
  for job in lfo-stats-refresh lfo-canary lfo-mode-refresh lfo-learn lfo-weekly-report; do
    sed "s#@ROOT@#$(pwd)#g" "systemd/$job.service.in" > ~/.config/systemd/user/$job.service
    cp "systemd/$job.timer" ~/.config/systemd/user/$job.timer
  done
  # The web page's host runner (orchestrator/hostrun.py): a path unit on runs/host-queue starts the dispatcher. Without
  # it the page still works, but its host commands wait and then say how to install it.
  for unit in lfo-host-runner.path lfo-host-runner.service; do
    sed "s#@ROOT@#$(pwd)#g" "systemd/$unit.in" > ~/.config/systemd/user/$unit
  done
  systemctl --user daemon-reload && systemctl --user enable --now lfo-stats-refresh.timer lfo-canary.timer lfo-mode-refresh.timer lfo-learn.timer lfo-weekly-report.timer lfo-host-runner.path
  systemctl --user list-timers --no-pager | grep -E 'lfo-' || true
  systemctl --user is-active lfo-host-runner.path >/dev/null && echo "host runner: lfo-host-runner.path active (watching runs/host-queue)" || echo "FAIL  lfo-host-runner.path is not active: systemctl --user status lfo-host-runner.path"
  echo "timers and the host runner installed; now run /opt/projects/ops/sync-host-config.sh --pull and commit in ops (host config is versioned there)"
  exit 0
fi

./selftest.sh
