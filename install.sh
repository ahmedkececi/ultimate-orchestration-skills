#!/usr/bin/env sh
# One-line installer for Ultimate Orchestration Skills (POSIX sh, no Node.js required).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client claude
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client antigravity

set -eu

REPO_URL="https://github.com/ahmedkececi/ultimate-orchestration-skills.git"
REF="main"
CLIENT=""
PRESET=""
CUSTOM_SKILLS=""
TARGET_DIR=""
TARGET_DIR_EXPLICIT=0
SOURCE_DIR=""
WITH_PROVIDER=0
DRY_RUN=0
ROLLBACK=0
ROLLBACK_SKILL=""

usage() {
  cat <<'EOF'
Ultimate Orchestration Skills — one-line installer

Usage:
  install.sh [options]

Options:
  --client <name>     Target client: codex (default), claude, or antigravity
  --preset <name>     Install a single coordinator preset:
                        sol | astra | opus | fable | neon
  --skills <list>     Install or update an explicit space- or comma-separated
                        list of skill folder names (overrides --client/--preset)
  --with-provider     Also install add-provider-orchestration-skills
  --rollback [skill]  Restore the newest backup(s) from skill-backups/ for
                        the given skill (or all backed-up skills); moves any
                        current folder to skill-backups/<skill>-pre-rollback-<UTC>/
                        instead of deleting it (supports --dir, --client, --dry-run)
  --dir <path>        Override destination skills directory
  --ref <branch|tag>  Git branch or tag to install (default: main)
  --source <path>     Copy from a local clone instead of cloning from GitHub
  --dry-run           Print what would be installed or rolled back without writing files
  -h, --help          Show this help message

Examples:
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client claude --with-provider
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client antigravity
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --preset sol
  sh install.sh --rollback --dir .claude/skills
  sh install.sh --rollback opus-orchestration --dir .claude/skills

Existing skill folders are never deleted: each one is moved to
<parent of the skills dir>/skill-backups/<skill>-<UTC timestamp>/ (outside the
skills dir, so clients do not load it as a duplicate skill) before the upstream
copy is installed, and files that are not part of upstream are listed.
EOF
}

fail() {
  printf 'error: %s\n' "$1" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --client)
      [ "$#" -ge 2 ] || fail "--client requires a value"
      CLIENT="$2"
      shift 2
      ;;
    --preset)
      [ "$#" -ge 2 ] || fail "--preset requires a value"
      PRESET="$2"
      shift 2
      ;;
    --skills)
      [ "$#" -ge 2 ] || fail "--skills requires a value"
      CUSTOM_SKILLS="$2"
      shift 2
      ;;
    --with-provider)
      WITH_PROVIDER=1
      shift
      ;;
    --dir)
      [ "$#" -ge 2 ] || fail "--dir requires a value"
      TARGET_DIR="$2"
      TARGET_DIR_EXPLICIT=1
      shift 2
      ;;
    --ref)
      [ "$#" -ge 2 ] || fail "--ref requires a value"
      REF="$2"
      shift 2
      ;;
    --source)
      [ "$#" -ge 2 ] || fail "--source requires a value"
      SOURCE_DIR="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --rollback)
      ROLLBACK=1
      if [ "$#" -ge 2 ]; then
        case "$2" in
          -*)
            shift
            ;;
          *)
            ROLLBACK_SKILL="$2"
            shift 2
            ;;
        esac
      else
        shift
      fi
      ;;
    --rollback=*)
      ROLLBACK=1
      ROLLBACK_SKILL=${1#--rollback=}
      [ -n "$ROLLBACK_SKILL" ] || fail "invalid skill name for --rollback: empty value"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "unknown option: $1 (use --help)"
      ;;
  esac
done

case "$REF" in
  ""|*..*|*[!A-Za-z0-9._/-]*)
    fail "invalid --ref value: $REF"
    ;;
esac

SKILLS=""
STARTER_CMD=""

if [ -n "$CUSTOM_SKILLS" ]; then
  case "$CUSTOM_SKILLS" in
    *[!a-z0-9,\ -]*)
      fail "invalid skill name in --skills: $CUSTOM_SKILLS"
      ;;
  esac
  NORMALIZED_CUSTOM=$(printf '%s' "$CUSTOM_SKILLS" | tr ',' ' ')
  set -f
  for skill in $NORMALIZED_CUSTOM; do
    case "$skill" in
      ""|-*|*[!a-z0-9-]*)
        set +f
        fail "invalid skill name in --skills: $skill"
        ;;
    esac
    case " $SKILLS " in
      *" $skill "*) ;;
      *) SKILLS="${SKILLS:+$SKILLS }$skill" ;;
    esac
  done
  set +f
  [ -n "$SKILLS" ] || fail "--skills must include at least one valid skill name"
  case " $SKILLS " in
    *" opus-orchestration "*|*" fable-orchestration "*)
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".claude/skills"
      STARTER_CMD="/opus-orchestration"
      ;;
    *" neon-orchestration "*)
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="/neon-orchestration"
      ;;
    *)
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="\$sol-orchestration"
      ;;
  esac
elif [ -n "$PRESET" ]; then
  case "$PRESET" in
    sol|sol-orchestration)
      SKILLS="sol-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="\$sol-orchestration"
      ;;
    astra|astra-orchestration)
      SKILLS="astra-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="\$astra-orchestration"
      ;;
    neon|neon-orchestration)
      SKILLS="neon-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="/neon-orchestration"
      ;;
    opus|opus-orchestration)
      SKILLS="opus-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".claude/skills"
      STARTER_CMD="/opus-orchestration"
      ;;
    fable|fable-orchestration)
      SKILLS="fable-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".claude/skills"
      STARTER_CMD="/fable-orchestration"
      ;;
    *)
      fail "unsupported --preset: $PRESET (expected: sol, astra, opus, fable, or neon)"
      ;;
  esac
else
  EFFECTIVE_CLIENT="${CLIENT:-codex}"
  case "$EFFECTIVE_CLIENT" in
    codex)
      SKILLS="sol-orchestration astra-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="\$sol-orchestration"
      ;;
    claude|claude-code)
      SKILLS="opus-orchestration fable-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".claude/skills"
      STARTER_CMD="/opus-orchestration"
      ;;
    antigravity|agy)
      SKILLS="neon-orchestration update-orchestration-skills update-ultimate-orchestration-skills autonomous-orchestration memory-audit"
      [ -n "$TARGET_DIR" ] || TARGET_DIR=".agents/skills"
      STARTER_CMD="/neon-orchestration"
      ;;
    *)
      fail "unsupported --client: $EFFECTIVE_CLIENT (expected: codex, claude, or antigravity)"
      ;;
  esac
fi

if [ "$WITH_PROVIDER" -eq 1 ]; then
  case " $SKILLS " in
    *" add-provider-orchestration-skills "*) ;;
    *) SKILLS="$SKILLS add-provider-orchestration-skills" ;;
  esac
fi

# Trim trailing slashes so dirname behaves the same for "dir" and "dir/".
TARGET_DIR_TRIMMED=$TARGET_DIR
while :; do
  case "$TARGET_DIR_TRIMMED" in
    ?*/) TARGET_DIR_TRIMMED=${TARGET_DIR_TRIMMED%/} ;;
    *) break ;;
  esac
done
BACKUP_ROOT="$(dirname -- "$TARGET_DIR_TRIMMED")/skill-backups"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)

# Print files that exist in the old folder ($1) but not in the upstream copy ($2).
warn_project_local() {
  old="$1"
  new="$2"
  [ -d "$new" ] || return 0
  find "$old" \( -type f -o -type l \) -print | while IFS= read -r path; do
    rel=${path#"$old"/}
    if [ ! -e "$new/$rel" ] && [ ! -L "$new/$rel" ]; then
      printf '  warning: project-local file not in upstream: %s\n' "$rel"
    fi
  done
}

# Pick a backup folder name that does not exist yet.
backup_path_for() {
  base="$BACKUP_ROOT/$1-$STAMP"
  candidate="$base"
  n=1
  while [ -e "$candidate" ] || [ -L "$candidate" ]; do
    n=$((n + 1))
    candidate="$base-$n"
  done
  printf '%s\n' "$candidate"
}

# Find the newest timestamped backup folder for a skill (ignores *-pre-rollback-*).
latest_backup_for() {
  target_skill="$1"
  best_path=""
  best_d=0
  best_t=0
  best_seq=0
  for entry in "$BACKUP_ROOT/$target_skill-"*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    [ -d "$entry" ] && [ ! -L "$entry" ] || continue
    base=$(basename -- "$entry")
    rest=${base#"$target_skill"-}
    case "$rest" in
      pre-rollback-*)
        continue
        ;;
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z)
        ts="$rest"
        seq=1
        ;;
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z-[0-9]*)
        ts=${rest%-*}
        seq=${rest##*-}
        case "$seq" in
          ""|*[!0-9]*) continue ;;
        esac
        ;;
      *)
        continue
        ;;
    esac
    d="1${ts%%T*}"
    t_part=${ts#*T}
    t="1${t_part%Z}"
    if [ -z "$best_path" ] \
      || [ "$d" -gt "$best_d" ] \
      || { [ "$d" -eq "$best_d" ] && [ "$t" -gt "$best_t" ]; } \
      || { [ "$d" -eq "$best_d" ] && [ "$t" -eq "$best_t" ] && [ "$seq" -gt "$best_seq" ]; }; then
      best_path="$entry"
      best_d="$d"
      best_t="$t"
      best_seq="$seq"
    fi
  done
  printf '%s\n' "$best_path"
}

# Discover all unique skill names that have timestamped backups in BACKUP_ROOT.
discover_backed_up_skills() {
  found=""
  for entry in "$BACKUP_ROOT"/*; do
    [ -d "$entry" ] && [ ! -L "$entry" ] || continue
    base=$(basename -- "$entry")
    case "$base" in
      *-pre-rollback-*)
        continue
        ;;
      *-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z)
        cand=${base%-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z}
        ;;
      *-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z-[0-9]*)
        tail_seq=${base##*-}
        case "$tail_seq" in
          ""|*[!0-9]*) continue ;;
        esac
        no_seq=${base%-*}
        cand=${no_seq%-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z}
        ;;
      *)
        continue
        ;;
    esac
    case "$cand" in
      ""|-*|*[!a-z0-9-]*) continue ;;
    esac
    case " $found " in
      *" $cand "*) ;;
      *) found="${found:+$found }$cand" ;;
    esac
  done
  printf '%s\n' "$found"
}

if [ "$ROLLBACK" -eq 1 ]; then
  if [ -n "$ROLLBACK_SKILL" ]; then
    case "$ROLLBACK_SKILL" in
      ""|-*|*[!a-z0-9-]*)
        fail "invalid skill name for --rollback: $ROLLBACK_SKILL"
        ;;
    esac
    # If caller omitted --dir/--client/--preset, infer Claude skills dir for opus/fable.
    if [ "$TARGET_DIR_EXPLICIT" -eq 0 ] && [ -z "$CLIENT" ] && [ -z "$PRESET" ]; then
      case "$ROLLBACK_SKILL" in
        opus-orchestration|fable-orchestration)
          TARGET_DIR=".claude/skills"
          TARGET_DIR_TRIMMED="$TARGET_DIR"
          BACKUP_ROOT="$(dirname -- "$TARGET_DIR_TRIMMED")/skill-backups"
          ;;
      esac
    fi
  fi
  [ -d "$BACKUP_ROOT" ] || fail "no backup directory found: $BACKUP_ROOT"

  ROLLBACK_TARGETS=""
  if [ -n "$ROLLBACK_SKILL" ]; then
    ROLLBACK_TARGETS="$ROLLBACK_SKILL"
  elif [ -n "$CUSTOM_SKILLS" ]; then
    ROLLBACK_TARGETS="$SKILLS"
  else
    ROLLBACK_TARGETS=$(discover_backed_up_skills)
  fi
  [ -n "$ROLLBACK_TARGETS" ] || fail "no restorable skill backups found in $BACKUP_ROOT"

  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'Dry run — no files written.\n'
    printf 'Rollback target: %s\n' "$TARGET_DIR"
    printf 'Backup root: %s\n' "$BACKUP_ROOT"
  else
    mkdir -p -- "$TARGET_DIR"
  fi

  for skill in $ROLLBACK_TARGETS; do
    backup=$(latest_backup_for "$skill")
    [ -n "$backup" ] || fail "no backup found for skill '$skill' in $BACKUP_ROOT"
    dst="$TARGET_DIR/$skill"
    if [ "$DRY_RUN" -eq 1 ]; then
      if [ -e "$dst" ] || [ -L "$dst" ]; then
        printf 'Would move current %s -> %s\n' "$dst" "$(backup_path_for "$skill-pre-rollback")"
      fi
      printf 'Would restore %s -> %s\n' "$backup" "$dst"
    else
      if [ -e "$dst" ] || [ -L "$dst" ]; then
        pre_backup=$(backup_path_for "$skill-pre-rollback")
        mv -- "$dst" "$pre_backup"
        printf 'Moved current %s -> %s\n' "$dst" "$pre_backup"
      fi
      mv -- "$backup" "$dst"
      printf 'Restored %s -> %s\n' "$backup" "$dst"
    fi
  done
  exit 0
fi

if [ "$DRY_RUN" -eq 1 ]; then
  printf 'Dry run — no files written.\n'
  printf 'Destination: %s\n' "$TARGET_DIR"
  printf 'Ref: %s\n' "$REF"
  printf 'Skills:\n'
  for skill in $SKILLS; do
    printf '  - %s\n' "$skill"
  done
  for skill in $SKILLS; do
    dst="$TARGET_DIR/$skill"
    if [ -e "$dst" ] || [ -L "$dst" ]; then
      printf 'Would back up %s -> %s\n' "$dst" "$(backup_path_for "$skill")"
      if [ -n "$SOURCE_DIR" ]; then
        warn_project_local "$dst" "$SOURCE_DIR/skills/$skill"
      else
        printf '  (project-local file check needs the upstream copy; it runs during a real install)\n'
      fi
    fi
  done
  exit 0
fi

TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf -- "$TMP_DIR"
  fi
}
trap cleanup 0 INT TERM

if [ -n "$SOURCE_DIR" ]; then
  REPO_ROOT="$SOURCE_DIR"
else
  command -v git >/dev/null 2>&1 || fail "git is required to install from GitHub"
  TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/ultimate-orchestration-skills.XXXXXXXX")
  git clone --depth 1 --branch "$REF" "$REPO_URL" "$TMP_DIR/repo" >/dev/null 2>&1 \
    || fail "failed to clone $REPO_URL (ref: $REF)"
  REPO_ROOT="$TMP_DIR/repo"
fi

[ -d "$REPO_ROOT/skills" ] || fail "skills directory not found under $REPO_ROOT"

mkdir -p -- "$TARGET_DIR"

for skill in $SKILLS; do
  src="$REPO_ROOT/skills/$skill"
  dst="$TARGET_DIR/$skill"
  [ -d "$src" ] || fail "missing skill directory: $src"
  if [ -e "$dst" ] || [ -L "$dst" ]; then
    backup=$(backup_path_for "$skill")
    mkdir -p -- "$BACKUP_ROOT"
    mv -- "$dst" "$backup"
    printf 'Backed up %s -> %s\n' "$dst" "$backup"
    warn_project_local "$backup" "$src"
  fi
  cp -R -- "$src" "$dst"
  printf 'Installed %s -> %s\n' "$skill" "$dst"
done

printf '\nDone! Open your client in this project root and paste:\n'
printf '  %s Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.\n' "$STARTER_CMD"
