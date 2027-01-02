#!/usr/bin/env sh
# One-line installer for Quebee (POSIX sh, no Node.js required).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client codex
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client claude
#   curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client antigravity

set -eu

REPO_URL="https://github.com/ahmedkececi/quebee.git"
REF="main"
REF_EXPLICIT=0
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
NO_HOOKS=0

usage() {
  cat <<'EOF'
Quebee — one-line installer

Usage:
  install.sh [options]

Options:
  --client <name>     Target client: codex (default), claude, or antigravity
  --preset <name>     Install a single coordinator preset:
                        sol | astra | opus | fable | neon
  --skills <list>     Install or update an explicit space- or comma-separated
                        list of skill folder names (overrides --client and --preset).
                        Without --dir, the highest-priority selected coordinator
                        sets the destination. In order: sol, astra, neon
                        (.agents/skills), then opus and fable (.claude/skills).
                        Helper-only installs use .agents/skills.
  --with-provider     Also install qb-add-provider
  --rollback [skill]  Restore the newest backup(s) scoped to the destination.
                        Moves current folders into a pre-rollback backup.
                        Supports --dir, --client and --dry-run.
  --dir <path>        Override destination skills directory
  --target <path>     Alias for --dir
  --ref <branch|tag>  Clone a Git ref instead of installing the latest release.
                        main is the development state.
  --source <path>     Copy from a local clone instead of cloning from GitHub
  --no-hooks          Leave the client's settings alone. By default the installer
                        adds the Quebee hooks for the project to them and keeps
                        every other entry. The choice holds for later updates.
  --dry-run           Print what would be installed or rolled back without writing files
  -h, --help          Show this help message

Examples:
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client codex
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client claude --with-provider
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client antigravity
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --preset sol
  sh install.sh --rollback --dir .claude/skills
  sh install.sh --rollback qb-opus --dir .claude/skills

Backups live beside the destination under
skill-backups/by-target/<destination name>/<UTC timestamp>-<sequence>/.
The installer stages all sources before activation and restores the previous
folders if activation fails. Unscoped legacy backups require manual inspection.
EOF
}

# These names predate the short skill prefix.
old_name() {
  case "$1" in
    qb-opus|qb-fable|qb-sol|qb-astra|qb-neon) printf '%s-orchestration' "${1#qb-}" ;;
    qb-benchmarks) printf 'update-orchestration-skills' ;;
    qb-add-provider) printf 'add-provider-orchestration-skills' ;;
    qb-overnight) printf 'autonomous-orchestration' ;;
    qb-memory) printf 'memory-audit' ;;
  esac
}

new_name() {
  for candidate in qb-opus qb-fable qb-sol qb-astra qb-neon qb-benchmarks qb-add-provider qb-overnight qb-memory; do
    if [ "$(old_name "$candidate")" = "$1" ]; then printf '%s' "$candidate"; return; fi
  done
  printf '%s' "$1"
}

previous_skill() {
  case "$1" in
    qb-add-provider|qb-astra|qb-awake|qb-benchmarks|qb-close|qb-fable|qb-memory|qb-neon|qb-opus|qb-overnight|qb-panel|qb-protect|qb-sol|qb-update)
      printf 'uos-%s' "${1#qb-}" ;;
  esac
}

named_skill() {
  [ -n "$1" ] && [ -f "$TARGET_PATH/$1/SKILL.md" ] &&
    awk -v name="$1" '
      { sub(/\r$/, "") }
      NR == 1 { if ($0 != "---") exit; next }
      $0 == "---" { closed = 1; exit }
      $0 == "name: " name { found = 1 }
      END { exit !(found && closed) }
    ' "$TARGET_PATH/$1/SKILL.md"
}

fail() {
  printf 'error: %s\n' "$1" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --client)
      case "${2:-}" in ""|-*) fail "--client requires a value" ;; esac
      CLIENT="$2"
      shift 2
      ;;
    --preset)
      case "${2:-}" in ""|-*) fail "--preset requires a value" ;; esac
      PRESET="$2"
      shift 2
      ;;
    --skills)
      case "${2:-}" in ""|-*) fail "--skills requires a value" ;; esac
      CUSTOM_SKILLS="$2"
      shift 2
      ;;
    --with-provider)
      WITH_PROVIDER=1
      shift
      ;;
    --dir|--target)
      case "${2:-}" in ""|-*) fail "$1 requires a value" ;; esac
      TARGET_DIR="$2"
      TARGET_DIR_EXPLICIT=1
      shift 2
      ;;
    --ref)
      [ "$#" -ge 2 ] || fail "--ref requires a value"
      case "$2" in -*) fail "--ref requires a value" ;; esac
      REF="$2"
      REF_EXPLICIT=1
      shift 2
      ;;
    --source)
      case "${2:-}" in ""|-*) fail "--source requires a value" ;; esac
      SOURCE_DIR="$2"
      shift 2
      ;;
    --no-hooks)
      NO_HOOKS=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --rollback)
      ROLLBACK=1
      if [ "$#" -ge 2 ]; then
        case "$2" in
          "") fail "invalid skill name for --rollback: empty value" ;;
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
    renamed=$(new_name "$skill")
    # Earlier installers list only the commands they know.
    if [ "$renamed" != "$skill" ] && [ "$ROLLBACK" -eq 0 ]; then ADD_POOL_COMMANDS=1; fi
    skill=$renamed
    case " $SKILLS " in
      *" $skill "*) ;;
      *) SKILLS="${SKILLS:+$SKILLS }$skill" ;;
    esac
  done
  set +f
  if [ "${ADD_POOL_COMMANDS:-0}" -eq 1 ]; then
    for skill in qb-protect qb-close qb-panel qb-awake; do
      case " $SKILLS " in *" $skill "*) ;; *) SKILLS="$SKILLS $skill" ;; esac
    done
  fi
  [ -n "$SKILLS" ] || fail "--skills must include at least one valid skill name"
elif [ -n "$PRESET" ]; then
  case "$PRESET" in
    sol|qb-sol|sol-orchestration)
      SKILLS="qb-sol qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    astra|qb-astra|astra-orchestration)
      SKILLS="qb-astra qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    neon|qb-neon|neon-orchestration)
      SKILLS="qb-neon qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    opus|qb-opus|opus-orchestration)
      SKILLS="qb-opus qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    fable|qb-fable|fable-orchestration)
      SKILLS="qb-fable qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    *)
      fail "unsupported --preset: $PRESET (expected: sol, astra, opus, fable, or neon)"
      ;;
  esac
else
  EFFECTIVE_CLIENT="${CLIENT:-codex}"
  case "$EFFECTIVE_CLIENT" in
    codex)
      SKILLS="qb-sol qb-astra qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    claude|claude-code)
      SKILLS="qb-opus qb-fable qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    antigravity|agy)
      SKILLS="qb-neon qb-benchmarks qb-update qb-overnight qb-memory qb-protect qb-close qb-panel qb-awake"
      ;;
    *)
      fail "unsupported --client: $EFFECTIVE_CLIENT (expected: codex, claude, or antigravity)"
      ;;
  esac
fi

if [ "$WITH_PROVIDER" -eq 1 ]; then
  case " $SKILLS " in
    *" qb-add-provider "*) ;;
    *) SKILLS="$SKILLS qb-add-provider" ;;
  esac
fi

STARTER_CMD=""
DEFAULT_TARGET_DIR=".agents/skills"
case " $SKILLS " in
  *" qb-sol "*) STARTER_CMD='$qb-sol' ;;
  *" qb-astra "*) STARTER_CMD='$qb-astra' ;;
  *" qb-neon "*) STARTER_CMD='/qb-neon' ;;
  *" qb-opus "*)
    STARTER_CMD='/qb-opus'
    DEFAULT_TARGET_DIR=".claude/skills"
    ;;
  *" qb-fable "*)
    STARTER_CMD='/qb-fable'
    DEFAULT_TARGET_DIR=".claude/skills"
    ;;
esac
TARGET_DIR=${TARGET_DIR:-$DEFAULT_TARGET_DIR}

# Resolve existing parent directories and symlinks before deriving the backup namespace.
physical_path() (
  item=$1
  case "$item" in
    /*) ;;
    [A-Za-z]:/* | [A-Za-z]:\\*)
      # Use forward slashes for dirname and keep any trailing newlines intact.
      item=$(printf '%s.' "$item" | tr '\\' /)
      item=${item%.}
      ;;
    *) item="$PWD/$item" ;;
  esac
  while [ "${item%/}" != "$item" ]; do
    case "$item" in / | [A-Za-z]:/) break ;; esac
    item=${item%/}
  done
  if [ -d "$item" ]; then
    cd -P -- "$item" || return 1
    # Command substitution drops trailing newlines, which would name another directory.
    case "$PWD" in *'
'*) return 1 ;; esac
    pwd -P
  elif [ -e "$item" ] || [ -L "$item" ]; then
    return 1
  else
    case "$item" in [A-Za-z]:/) return 1 ;; esac
    parent=$(dirname -- "$item") || return 1
    # dirname can return a bare drive letter for a child of a drive root.
    case "$parent" in [A-Za-z]:) parent="$parent/" ;; esac
    parent=$(physical_path "$parent") || return 1
    case "$(basename -- "$item")" in
      .) printf '%s\n' "$parent" ;;
      ..)
        case "$parent" in
          [A-Za-z]:/*)
            parent=${parent%/*}
            case "$parent" in [A-Za-z]:) parent="$parent/" ;; esac
            printf '%s\n' "$parent"
            ;;
          *) dirname -- "$parent" ;;
        esac
        ;;
      *) printf '%s/%s\n' "${parent%/}" "$(basename -- "$item")" ;;
    esac
  fi
)

if [ "$ROLLBACK" -eq 1 ] && [ -n "$ROLLBACK_SKILL" ]; then
  case "$ROLLBACK_SKILL" in
    -*|*[!a-z0-9-]*) fail "invalid skill name for --rollback: $ROLLBACK_SKILL" ;;
  esac
  if [ "$TARGET_DIR_EXPLICIT" -eq 0 ] && [ -z "$CLIENT" ] && [ -z "$PRESET" ]; then
    case "$ROLLBACK_SKILL" in qb-opus|qb-fable) TARGET_DIR=".claude/skills" ;; esac
  fi
fi

case "$TARGET_DIR" in
  *'
'*) fail "the skills path cannot contain a newline" ;;
esac
TARGET_PATH=$(physical_path "$TARGET_DIR") || fail "invalid destination: $TARGET_DIR"
[ "$TARGET_PATH" != / ] || fail "the filesystem root cannot be a skills directory"
case "$TARGET_PATH" in
  *'
'*) fail "the skills path cannot contain a newline" ;;
esac
TARGET_PARENT=$(dirname -- "$TARGET_PATH")
BACKUP_PARENT="${TARGET_PARENT%/}/skill-backups"
[ "$TARGET_PATH" != "$BACKUP_PARENT" ] || fail "skill-backups is reserved beside the destination"
BACKUP_ROOT="$BACKUP_PARENT/by-target/$(basename -- "$TARGET_PATH")"
LOCK_DIR="$BACKUP_ROOT/.lock"
TXN="$BACKUP_ROOT/.transaction"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
TMP_DIR=""
LOCK_HELD=0

exists() { [ -e "$1" ] || [ -L "$1" ]; }

if [ "$ROLLBACK" -eq 0 ]; then
  for old_path in "$TARGET_PATH"/uos-*; do
    old=${old_path##*/}
    skill=qb-${old#uos-}
    [ -n "$(previous_skill "$skill")" ] && named_skill "$old" || continue
    case " $SKILLS " in *" $skill "*) ;; *) SKILLS="$SKILLS $skill" ;; esac
  done
fi

download() {
  if command -v curl >/dev/null 2>&1; then
    curl -q -fsSL --proto '=https' --proto-redir '=https' -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then
    wget --https-only --no-hsts -q -O "$2" "$1"
  else
    fail "curl or wget is required to download the release"
  fi || fail "failed to download $1"
}

clone_ref() {
  command -v git >/dev/null 2>&1 || fail "git is required to clone $REF"
  REPO_ROOT="$TMP_DIR/repo"
  git clone --depth 1 --branch "$REF" "$REPO_URL" "$REPO_ROOT" >/dev/null 2>&1 \
    || fail "failed to clone $REPO_URL (ref: $REF)"
}

fetch_release() {
  command -v python3 >/dev/null 2>&1 || fail "python3 is required to verify the release"
  download "https://api.github.com/repos/ahmedkececi/quebee/releases/latest" "$TMP_DIR/latest"
  REF=$(python3 -I -B - "$TMP_DIR/latest" <<'PY'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as source:
    release = json.load(source)
tag = release.get("tag_name")
if release.get("draft") or release.get("prerelease") or not isinstance(tag, str) or not re.fullmatch(
        r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
    sys.exit("Expected a published release tag like vX.Y.Z")
print(tag)
PY
  ) || fail "invalid latest release"
  case "$REF" in
    v[0-3].*|v4.[0-2].*|v4.3.[01])
      printf 'Release %s has no checksum. Cloning its tag.\n' "$REF" >&2
      clone_ref
      return
      ;;
  esac

  name=quebee-${REF#v}
  url="${REPO_URL%.git}/releases/download/$REF"
  download "$url/SHA256SUMS" "$TMP_DIR/SHA256SUMS"
  download "$url/$name.tar.gz" "$TMP_DIR/$name.tar.gz"
  REPO_ROOT="$TMP_DIR/$name"
  python3 -I -B - "$REPO_ROOT" <<'PY' || fail "could not verify or unpack $REF"
import gzip
import hashlib
import io
from pathlib import Path
import sys
import tarfile

root = Path(sys.argv[1])
archive = root.parent / (root.name + ".tar.gz")
data = archive.read_bytes()
digest = hashlib.sha256(data).hexdigest()
sums = (root.parent / "SHA256SUMS").read_text(encoding="ascii")
if sums.split() != [digest, archive.name]:
    sys.exit("Missing or incorrect SHA-256 for " + archive.name)

# Read through the gzip trailer and check every member before writing any files.
with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), mode="r:") as bundle:
    for member in bundle.getmembers():
        parts = member.name.split("/")
        if (parts[0] != root.name or ".." in parts or ".git" in parts or "\\" in member.name or ":" in member.name
                or not (member.isfile() or member.isdir())):
            sys.exit("Unsafe release archive member: " + repr(member.name))
        member.mode &= 0o755
    bundle.extractall(root.parent)
PY
  printf 'Verified SHA-256 for %s\n' "$REF"
}

validate_sources() {
  [ -d "$REPO_ROOT/skills" ] || fail "skills directory not found under $REPO_ROOT"
  for selected in $SKILLS; do
    [ -f "$REPO_ROOT/skills/$selected/SKILL.md" ] ||
      fail "missing skill source: $REPO_ROOT/skills/$selected/SKILL.md"
  done
}

# Print local files before moving an existing folder to the scoped backup.
warn_project_local() (
  old=$1
  new=$2
  [ -d "$new" ] || return 0
  find -H "$old" \( -type f -o -type l \) -print | while IFS= read -r path; do
    rel=${path#"$old"/}
    if ! exists "$new/$rel"; then
      printf '  warning: project-local file not in upstream: %s\n' "$rel"
    fi
  done
)

backup_group() (
  seq=1
  # Names must keep sorting in activation order when the clock moves backwards.
  last=""
  LC_ALL=C
  export LC_ALL
  for group in "$BACKUP_ROOT/$1"????????T??????Z-*; do
    ! exists "$group" || last=${group##*/}
  done
  if [ -n "$last" ]; then
    last=${last#"$1"}
    stamp=${last%%-*}
    if [ "$(printf '%s\n%s\n' "$STAMP" "$stamp" | sort | tail -n 1)" = "$stamp" ]; then
      number=${last#*-}
      case "$number" in ""|*[!0-9]*) ;; *)
        STAMP=$stamp
        seq=$(expr "$number" + 1)
        ;;
      esac
    fi
  fi
  while :; do
    group=$(printf '%s%s-%06d' "$1" "$STAMP" "$seq")
    if ! exists "$BACKUP_ROOT/$group"; then
      printf '%s\n' "$BACKUP_ROOT/$group"
      return
    fi
    seq=$((seq + 1))
  done
)

restorable_group() (
  [ -d "$1" ] && [ ! -L "$1" ] && [ -f "$1/manifest" ] || return 1
  IFS= read -r destination < "$1/manifest" || return 1
  [ "$destination" != "target=$TARGET_PATH" ] || return 0
  # On a case-insensitive filesystem, Skills and skills are the same folder.
  destination=${destination#target=}
  if [ -d "$destination" ] && [ -d "$TARGET_PATH" ]; then
    [ ! -L "$destination" ] && [ "$(ls -di "$destination" | awk '{print $1}')" = "$(ls -di "$TARGET_PATH" | awk '{print $1}')" ] &&
      [ "$(ls -di "$(dirname -- "$destination")" | awk '{print $1}')" = "$(ls -di "$TARGET_PARENT" | awk '{print $1}')" ]
    return
  fi
  [ "$(printf '%s' "$destination" | tr '[:upper:]' '[:lower:]')" = \
    "$(printf '%s' "$TARGET_PATH" | tr '[:upper:]' '[:lower:]')" ] || return 1
  recorded=$(cd -P -- "$(dirname -- "$destination")" 2>/dev/null && ls -di .) || return 1
  [ "$recorded" = "$(cd -P -- "$TARGET_PARENT" && ls -di .)" ]
)

latest_backup_for() (
  best=""
  # Backup names have a UTC timestamp and a fixed-width sequence for the same second.
  LC_ALL=C
  export LC_ALL
  for group in "$BACKUP_ROOT"/????????T??????Z-*; do
    restorable_group "$group" || continue
    # A skill installed as a symlink is backed up as that link.
    [ -d "$group/$1" ] || [ -L "$group/$1" ] || continue
    best="$group/$1"
  done
  printf '%s\n' "$best"
)

discover_backed_up_skills() (
  found=""
  for group in "$BACKUP_ROOT"/????????T??????Z-*; do
    restorable_group "$group" || continue
    for folder in "$group"/*; do
      [ -d "$folder" ] || [ -L "$folder" ] || continue
      name=$(basename -- "$folder")
      case "$name" in ""|-*|*[!a-z0-9-]*) continue ;; esac
      case " $found " in
        *" $name "*) ;;
        *) found="${found:+$found }$name" ;;
      esac
    done
  done
  printf '%s\n' "$found"
)

# The old directory is the journal's commit marker. It is renamed only once
# all active folders are ready. Before that rename, undo moves in the journal.
recover_transaction() (
  [ -d "$TXN" ] || return 0
  [ ! -L "$TXN" ] || return 1
  if [ -f "$TXN/activating" ]; then
    IFS= read -r committed < "$TXN/commit" || return 1
    case "$committed" in "$BACKUP_ROOT/"*) ;; *) return 1 ;; esac
    if [ ! -d "$committed" ]; then
      IFS= read -r items < "$TXN/skills" || return 1
      for item in $items; do
        to="$TARGET_PATH/$item"
        prior="$TXN/old/$item"
        from="$TXN/new/$item"
        if [ -f "$TXN/restore/$item" ]; then
          IFS= read -r from < "$TXN/restore/$item" || return 1
          case "$from" in "$BACKUP_ROOT/"*) ;; *) return 1 ;; esac
        fi
        if ! exists "$from" && exists "$to"; then
          mv -- "$to" "$from" || return 1
        fi
        if exists "$prior"; then
          mv -- "$prior" "$to" || return 1
        fi
      done
      for prior in "$TXN/old/.renamed"/*; do
        exists "$prior" || continue
        to="$TARGET_PATH/${prior##*/}"
        if exists "$to"; then return 1; fi
        mv -- "$prior" "$to" || return 1
      done
    fi
  fi
  rm -rf -- "$TXN"
)

cleanup() {
  exit_status=$?
  trap '' HUP INT TERM
  if [ "$LOCK_HELD" -eq 1 ]; then
    if recover_transaction; then
      rm -f -- "$LOCK_DIR/pid"
      rmdir -- "$LOCK_DIR"
    else
      printf 'error: recovery is needed in %s\n' "$TXN" >&2
      exit_status=1
    fi
  fi
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf -- "$TMP_DIR"
  fi
  exit "$exit_status"
}
trap cleanup 0
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

claim_lock() {
  for directory in "$BACKUP_PARENT" "$BACKUP_PARENT/by-target" "$BACKUP_ROOT"; do
    [ ! -L "$directory" ] || fail "backup directory cannot be a symlink: $directory"
  done
  mkdir -p -- "$BACKUP_ROOT"
  # Finish taking the lock before a signal can end the script, or no one could release it.
  signal_status=0
  trap 'signal_status=129' HUP
  trap 'signal_status=130' INT
  trap 'signal_status=143' TERM
  if ! mkdir -- "$LOCK_DIR" 2>/dev/null; then
    # Serialize reclaiming a dead owner's lock with other recovery attempts.
    reclaim="$BACKUP_ROOT/.recovery"
    mkdir -- "$reclaim" 2>/dev/null || fail "another installer is recovering $TARGET_PATH"
    if (
      IFS= read -r owner < "$LOCK_DIR/pid" || exit 1
      case "$owner" in ""|0|*[!0-9]*) exit 1 ;; esac
      ! kill -0 "$owner" 2>/dev/null || exit 1
      recover_transaction || exit 1
      rm -- "$LOCK_DIR/pid" && rmdir -- "$LOCK_DIR"
    ); then
      rmdir -- "$reclaim"
      mkdir -- "$LOCK_DIR" 2>/dev/null || fail "another installer is using $TARGET_PATH"
    else
      rmdir -- "$reclaim"
      fail "destination is locked or recovery is needed: $TARGET_PATH"
    fi
  fi
  LOCK_HELD=1
  printf '%s\n' "$$" > "$LOCK_DIR/pid"
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  [ "$signal_status" -eq 0 ] || exit "$signal_status"
}

filesystem_device() {
  if stat -c '%d' -- "$1" 2>/dev/null; then
    return
  fi
  stat -f '%d' -- "$1"
}

rollback_plan() {
  if [ -n "$ROLLBACK_SKILL" ]; then
    SELECTED="$ROLLBACK_SKILL"
  elif [ -n "$CUSTOM_SKILLS" ]; then
    SELECTED="$SKILLS"
  else
    SELECTED=$(discover_backed_up_skills)
  fi
  [ -n "$SELECTED" ] ||
    fail "no restorable backups for $TARGET_PATH; verify any legacy backups in $BACKUP_PARENT manually"
  for skill in $SELECTED; do
    backup=$(latest_backup_for "$skill")
    [ -n "$backup" ] ||
      fail "no scoped backup for '$skill' in $BACKUP_ROOT; verify any legacy backups manually"
    if [ "$DRY_RUN" -eq 1 ]; then
      if exists "$TARGET_PATH/$skill"; then
        printf 'Would move current %s/%s into a pre-rollback backup in %s\n' "$TARGET_PATH" "$skill" "$BACKUP_ROOT"
      fi
      printf 'Would restore %s -> %s/%s\n' "$backup" "$TARGET_PATH" "$skill"
    else
      printf '%s\n' "$backup" > "$TXN/restore/$skill"
    fi
  done
}

if [ "$ROLLBACK" -eq 1 ] && [ "$DRY_RUN" -eq 1 ]; then
  printf 'Dry run — no files written.\nRollback target: %s\nBackup root: %s\n' "$TARGET_PATH" "$BACKUP_ROOT"
  rollback_plan
  exit 0
fi

if [ "$ROLLBACK" -eq 0 ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'Dry run — no files written.\n'
  fi
  printf 'Destination: %s\n' "$TARGET_PATH"
  if [ -n "$CUSTOM_SKILLS" ] && [ -n "$CLIENT" ]; then
    printf '%s\n' "--skills overrides --client $CLIENT"
  fi
  if [ -n "$SOURCE_DIR" ]; then
    case "$SOURCE_DIR" in
      *'
'*) fail "the source path cannot contain a newline" ;;
    esac
    REPO_ROOT=$(physical_path "$SOURCE_DIR") || fail "invalid source: $SOURCE_DIR"
    validate_sources
  elif [ "$DRY_RUN" -eq 0 ]; then
    TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/quebee.XXXXXXXX")
    if [ "$REF_EXPLICIT" -eq 1 ]; then clone_ref; else fetch_release; fi
    validate_sources
  elif [ "$REF_EXPLICIT" -eq 0 ]; then
    REF="latest release"
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'Ref: %s\nSkills:\n' "$REF"
    if [ -n "$SOURCE_DIR" ]; then
      printf 'Validated local SKILL.md files in %s\n' "$REPO_ROOT"
    else
      printf 'Remote source files will be validated after fetching the ref during installation.\n'
    fi
    for skill in $SKILLS; do
      printf '  - %s\n' "$skill"
      previous=$(previous_skill "$skill")
      if named_skill "$previous"; then
        printf 'Would back up %s/%s under %s\n' "$TARGET_PATH" "$previous" "$BACKUP_ROOT"
      fi
      old=$(old_name "$skill")
      if named_skill "$old"; then
        printf 'Would rename %s to %s and keep the old folder under %s/renamed\n' "$old" "$skill" "$BACKUP_PARENT"
      fi
      if exists "$TARGET_PATH/$skill"; then
        printf 'Would back up %s/%s under %s\n' "$TARGET_PATH" "$skill" "$BACKUP_ROOT"
        if [ -n "$SOURCE_DIR" ]; then
          warn_project_local "$TARGET_PATH/$skill" "$REPO_ROOT/skills/$skill"
        fi
      fi
    done
    case " $SKILLS " in
      *" qb-benchmarks "*)
        [ "$NO_HOOKS" -eq 1 ] || printf 'Would add missing Quebee hooks to the client settings of the project and keep every other entry\n' ;;
    esac
    exit 0
  fi
fi

claim_lock
mkdir -- "$TXN"
mkdir -- "$TXN/old" "$TXN/new" "$TXN/restore"
if [ "$ROLLBACK" -eq 1 ]; then
  rollback_plan
  commit=$(backup_group "pre-rollback-")
  source_path=$BACKUP_ROOT
  source_version=rollback
else
  SELECTED=$SKILLS
  commit=$(backup_group "")
  source_path=${SOURCE_DIR:+$REPO_ROOT}
  source_path=${source_path:-$REPO_URL}
  source_version=$REF
  if [ -e "$REPO_ROOT/.git" ] && command -v git >/dev/null 2>&1; then
    source_version=$(git -C "$REPO_ROOT" rev-parse --verify HEAD 2>/dev/null) || source_version=$REF
  fi
  for skill in $SELECTED; do
    cp -R -- "$REPO_ROOT/skills/$skill" "$TXN/new/$skill" ||
      fail "could not stage skill '$skill'"
    [ -f "$TXN/new/$skill/SKILL.md" ] || fail "incomplete staged skill '$skill'"
    if [ -d "$TARGET_PATH/$skill" ]; then
      warn_project_local "$TARGET_PATH/$skill" "$TXN/new/$skill"
    fi
  done
fi

printf 'target=%s\nsource=%s\nversion=%s\n' "$TARGET_PATH" "$source_path" "$source_version" > "$TXN/old/manifest"
printf '%s\n' "$commit" > "$TXN/commit"
printf '%s\n' "$SELECTED" > "$TXN/skills"
mkdir -p -- "$TARGET_PATH"
target_device=$(filesystem_device "$TARGET_PATH") || fail "cannot identify the destination filesystem"
backup_device=$(filesystem_device "$BACKUP_ROOT") || fail "cannot identify the backup filesystem"
[ "$target_device" = "$backup_device" ] || fail "destination and backup directory must share a filesystem"
: > "$TXN/activating"
for skill in $SELECTED; do
  dst="$TARGET_PATH/$skill"
  from="$TXN/new/$skill"
  if [ "$ROLLBACK" -eq 1 ]; then
    IFS= read -r from < "$TXN/restore/$skill"
  fi
  if exists "$dst"; then
    mv -- "$dst" "$TXN/old/$skill" || fail "could not preserve '$skill'"
  fi
  mv -- "$from" "$dst" || fail "could not activate '$skill'"
  if [ "$ROLLBACK" -eq 0 ]; then
    previous=$(previous_skill "$skill")
    if named_skill "$previous"; then
      mkdir -p -- "$TXN/old/.renamed"
      mv -- "$TARGET_PATH/$previous" "$TXN/old/.renamed/$previous" || fail "could not back up '$previous'"
    fi
  fi
done
mv -- "$TXN/old" "$commit" || fail "could not publish backup"

for skill in $SELECTED; do
  if exists "$commit/$skill"; then
    if [ "$ROLLBACK" -eq 1 ]; then action="Moved current"; else action="Backed up"; fi
    printf '%s %s/%s -> %s/%s\n' "$action" "$TARGET_PATH" "$skill" "$commit" "$skill"
  fi
  if [ "$ROLLBACK" -eq 1 ]; then
    IFS= read -r backup < "$TXN/restore/$skill"
    printf 'Restored %s -> %s/%s\n' "$backup" "$TARGET_PATH" "$skill"
  else
    printf 'Installed %s -> %s/%s\n' "$skill" "$TARGET_PATH" "$skill"
    previous=$(previous_skill "$skill")
    if [ -n "$previous" ] && exists "$commit/.renamed/$previous"; then
      printf 'Backed up %s/%s -> %s/.renamed/%s\n' "$TARGET_PATH" "$previous" "$commit" "$previous"
    fi
  fi
done
# An old name beside the new one would load the same skill twice.
if [ "$ROLLBACK" -eq 0 ]; then
  renamed_dir="$BACKUP_PARENT/renamed/$(date -u +%Y%m%dT%H%M%SZ)"
  for skill in $SKILLS; do
    old=$(old_name "$skill")
    named_skill "$old" || continue
    # `npx skills` can link a skill from .agents/skills. Drop only the link; its files stay where they are.
    if [ -L "$TARGET_PATH/$old" ]; then
      rm "$TARGET_PATH/$old"
      printf 'Renamed %s to %s. Removed the old link\n' "$old" "$skill"
      if [ -d "$TARGET_PATH/$skill/scripts" ]; then
        mkdir "$TARGET_PATH/$old"
        ln -s "../$skill/scripts" "$TARGET_PATH/$old/scripts" 2>/dev/null || cp -R "$TARGET_PATH/$skill/scripts" "$TARGET_PATH/$old/scripts"
      fi
      continue
    fi
    if [ -d "$TARGET_PATH/$old" ]; then
      mkdir -p "$renamed_dir"
      mv "$TARGET_PATH/$old" "$renamed_dir/$old"
      printf 'Renamed %s to %s. The old folder is in %s\n' "$old" "$skill" "$renamed_dir"
      # Hooks and saved commands can still name the old script path. Without SKILL.md this is not a skill.
      if [ -d "$TARGET_PATH/$skill/scripts" ]; then
        mkdir "$TARGET_PATH/$old"
        ln -s "../$skill/scripts" "$TARGET_PATH/$old/scripts" 2>/dev/null || cp -R "$TARGET_PATH/$skill/scripts" "$TARGET_PATH/$old/scripts"
        printf 'Kept %s/scripts as a link, so existing hooks keep working\n' "$old"
      fi
    fi
  done
fi
# The hooks connect the client to Quebee. Every install and update comes through here, so nobody is left without them.
# After a step back, the newer script takes out the hooks that the older version does not know.
updater="$TARGET_PATH/qb-benchmarks/scripts/auto_update.py"
if [ "$ROLLBACK" -eq 1 ]; then
  hooks="prune"
  updater="$commit/qb-benchmarks/scripts/auto_update.py"
elif [ "$NO_HOOKS" -eq 1 ]; then hooks="never"
else hooks="setup"; fi
case " $(printf '%s' "$SELECTED" | tr '\n' ' ') " in
  *" qb-benchmarks "*)
    # Older versions have no such command, and Windows may offer a python3 that only opens the Store.
    if [ -f "${updater%/*}/client_hooks.py" ]; then
      ready=0
      for python in python3 python; do
        if "$python" -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
          if "$python" -I -B "$updater" hooks "$hooks" --skills "$TARGET_PATH"; then ready=1; fi
          break
        fi
      done
      [ "$ready" -eq 1 ] || printf 'warning: the Quebee hooks were not set up. Python 3.9 or newer is needed.\n' >&2
    fi
    ;;
esac
# The short command `qb` opens the panel. The install is complete without it.
opener="$TARGET_PATH/qb-benchmarks/scripts/qb.py"
if [ "$ROLLBACK" -eq 0 ] && [ -f "$opener" ] && command -v python3 >/dev/null 2>&1; then
  python3 -I -B "$opener" --setup 2>/dev/null || :
fi
if [ "$ROLLBACK" -eq 0 ] && [ -n "$STARTER_CMD" ]; then
  printf '\nDone! Open your client in this project root and paste:\n'
  printf '  %s Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.\n' "$STARTER_CMD"
  printf '\nThen type qb in the project. The panel shows your next step.\n'
elif [ "$ROLLBACK" -eq 0 ]; then
  printf '\nDone! Usage for the installed skills:\n'
  for skill in $SKILLS; do
    case "$skill" in
      qb-memory) example="scripts/extract_transcripts.py" ;;
      qb-benchmarks) example="scripts/refresh.py" ;;
      *) example="" ;;
    esac
    skill_dir="$TARGET_PATH/$skill"
    if [ -n "$example" ] && [ -f "$skill_dir/$example" ]; then
      quoted_script=$(printf '%s' "$skill_dir/$example" | sed "s/'/'\\\\''/g")
      printf "  python3 -I -B '%s' --help\n" "$quoted_script"
    else
      printf '  Read %s/SKILL.md for usage instructions.\n' "$skill_dir"
    fi
  done
fi
