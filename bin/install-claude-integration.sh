#!/usr/bin/env bash
# install-claude-integration.sh - connect a Claude Code profile to this orchestrator. Idempotent; safe to re-run.
#
# Usage: bin/install-claude-integration.sh --profile personal|work [CONFIG_DIR]
#   CONFIG_DIR  the profile's folder (default ~/.claude; a second profile is wherever its CLAUDE_CONFIG_DIR points)
#
# What it does, and nothing else:
#   1. renders integrations/claude-code/SKILL.md.in with this project's path into CONFIG_DIR/skills/local-first-orchestrator/SKILL.md
#      (a copy, not a symlink: a link into a drive that is not mounted would leave a dangling skill);
#   2. adds one SessionStart hook to CONFIG_DIR/settings.json running bin/lfo-session-status --profile PROFILE,
#      keeping every other setting and hook, after a dated backup of the file; an existing lfo-session-status hook
#      is replaced, never duplicated.
# The work profile gets the same skill; its session-start line limits delegation to local_only.
set -euo pipefail
PROFILE=""
if [ "${1:-}" = "--profile" ]; then PROFILE="${2:-}"; shift 2 || true; fi
case "$PROFILE" in personal|work) ;; *) echo "usage: bin/install-claude-integration.sh --profile personal|work [CONFIG_DIR]" >&2; exit 2;; esac
CONFIG_DIR="${1:-$HOME/.claude}"
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
command -v jq >/dev/null || { echo "FAIL  jq is required to edit settings.json safely; install it (Debian/Ubuntu: sudo apt install jq) and re-run" >&2; exit 1; }
command -v python3 >/dev/null || { echo "FAIL  python3 is required by the session-start hook; install it and re-run" >&2; exit 1; }
[ -d "$CONFIG_DIR" ] || { echo "FAIL  $CONFIG_DIR does not exist; start Claude Code once with that profile first" >&2; exit 1; }

skill_dir="$CONFIG_DIR/skills/local-first-orchestrator"
mkdir -p "$skill_dir"
sed "s|@LFO_ROOT@|$ROOT|g" "$ROOT/integrations/claude-code/SKILL.md.in" > "$skill_dir/SKILL.md.tmp"
mv "$skill_dir/SKILL.md.tmp" "$skill_dir/SKILL.md"
echo "ok    skill: $skill_dir/SKILL.md"

settings="$CONFIG_DIR/settings.json"
[ -f "$settings" ] || echo '{}' > "$settings"
jq -e . "$settings" >/dev/null || { echo "FAIL  $settings is not valid JSON; fix it first (Claude Code ignores a broken settings file)" >&2; exit 1; }
cmd="[ -x $ROOT/bin/lfo-session-status ] && $ROOT/bin/lfo-session-status --profile $PROFILE 2>/dev/null || true"
cp -p "$settings" "$settings.bak-lfo-$(date +%Y%m%d%H%M%S)"
jq --arg cmd "$cmd" '
  .hooks //= {} | .hooks.SessionStart //= [] |
  .hooks.SessionStart |= map(select(([.hooks[]?.command // ""] | map(test("lfo-session-status")) | any) | not)) |
  .hooks.SessionStart += [{hooks: [{type: "command", command: $cmd, timeout: 10, statusMessage: "Checking the Local-First Orchestrator..."}]}]
' "$settings" > "$settings.tmp"
mv "$settings.tmp" "$settings"
jq -e --arg cmd "$cmd" '[.hooks.SessionStart[].hooks[] | select(.command == $cmd)] | length == 1' "$settings" >/dev/null \
  || { echo "FAIL  the hook did not land in $settings; the backup is beside it" >&2; exit 1; }
echo "ok    SessionStart hook (--profile $PROFILE): $settings"
echo "Start a new session (or open /hooks once) for the hook to load."
