#!/usr/bin/env sh
# Optional git pre-commit hook enforcing at most one records-only commit per session.
# Install: cp examples/hooks/pre-commit-records-guard.sh .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
set -eu

ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

SCRIPT=""
if [ -n "${ORCHESTRATION_SCRIPTS_DIR:-}" ] && [ -f "$ORCHESTRATION_SCRIPTS_DIR/records_commit_guard.py" ]; then
  SCRIPT="$ORCHESTRATION_SCRIPTS_DIR/records_commit_guard.py"
else
  for candidate in \
    "$ROOT/.claude/skills/update-orchestration-skills/scripts/records_commit_guard.py" \
    "$ROOT/.agents/skills/update-orchestration-skills/scripts/records_commit_guard.py" \
    "$ROOT/skills/update-orchestration-skills/scripts/records_commit_guard.py" \
    "${HOME:-}/.claude/skills/update-orchestration-skills/scripts/records_commit_guard.py" \
    "${HOME:-}/.agents/skills/update-orchestration-skills/scripts/records_commit_guard.py"; do
    if [ -f "$candidate" ]; then
      SCRIPT="$candidate"
      break
    fi
  done
fi

if [ -z "$SCRIPT" ]; then
  printf '%s\n' "WARNING: records_commit_guard.py not found; skipping records-only commit check." >&2
  exit 0
fi

exec python3 -I -B "$SCRIPT" --workspace "$ROOT"
