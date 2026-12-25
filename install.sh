#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
TIMESTAMP="$(date +"%Y%m%d-%H%M%S")"
BACKUP_DIR="$CODEX_HOME/backups/$TIMESTAMP"

DRY_RUN=false
ONLY="all"
BACKUP_CREATED=false

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Install AGENTS.md, subagents (agents/*.toml), and skills (skills/*) into CODEX_HOME
(defaults to ~/.codex) by copying files and automatically backing up any overwritten targets.

Options:
  --only <part>   Install only one part: all (default), agents-md, agents, skills
  --dry-run       Preview backup and copy actions without modifying CODEX_HOME
  -h, --help      Show this help message

Environment:
  CODEX_HOME      Target Codex home directory (default: ~/.codex)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --only)
      if [[ $# -lt 2 ]]; then
        echo "Error: --only requires an argument (all|agents-md|agents|skills)" >&2
        exit 1
      fi
      ONLY="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

case "$ONLY" in
  all|agents-md|agents|skills) ;;
  *)
    echo "Error: Invalid --only value '$ONLY' (expected: all, agents-md, agents, skills)" >&2
    exit 1
    ;;
esac

log() {
  printf '%s\n' "$*"
}

backup_target() {
  local src="$1"
  local rel="$2"
  local dst="$BACKUP_DIR/$rel"

  if [[ ! -e "$src" && ! -L "$src" ]]; then
    return 0
  fi

  if [[ "$DRY_RUN" == true ]]; then
    log "[dry-run] backup: $src -> $dst"
    BACKUP_CREATED=true
    return 0
  fi

  mkdir -p "$(dirname "$dst")"
  if [[ -L "$src" ]]; then
    cp -P "$src" "$dst"
  elif [[ -d "$src" ]]; then
    cp -Rp "$src" "$dst"
  else
    cp -p "$src" "$dst"
  fi
  BACKUP_CREATED=true
}

install_agents_md() {
  local src="$SCRIPT_DIR/AGENTS.md"
  local dst="$CODEX_HOME/AGENTS.md"

  if [[ ! -f "$src" ]]; then
    echo "Error: Missing $src" >&2
    exit 1
  fi

  backup_target "$dst" "AGENTS.md"

  if [[ "$DRY_RUN" == true ]]; then
    log "[dry-run] copy: $src -> $dst"
    return 0
  fi

  mkdir -p "$CODEX_HOME"
  rm -f "$dst"
  cp -p "$src" "$dst"
  log "Installed AGENTS.md -> $dst"
}

install_agents() {
  local src_dir="$SCRIPT_DIR/agents"
  local dst_dir="$CODEX_HOME/agents"
  local count=0

  if [[ ! -d "$src_dir" ]]; then
    echo "Error: Missing $src_dir" >&2
    exit 1
  fi

  if [[ "$DRY_RUN" != true ]]; then
    mkdir -p "$dst_dir"
  fi

  for src in "$src_dir"/*.toml; do
    [[ -e "$src" ]] || continue
    local name
    name="$(basename "$src")"
    local dst="$dst_dir/$name"

    backup_target "$dst" "agents/$name"

    if [[ "$DRY_RUN" == true ]]; then
      log "[dry-run] copy: $src -> $dst"
    else
      rm -f "$dst"
      cp -p "$src" "$dst"
    fi
    count=$((count + 1))
  done

  log "Installed $count subagent(s) -> $dst_dir"
}

install_skills() {
  local src_dir="$SCRIPT_DIR/skills"
  local dst_dir="$CODEX_HOME/skills"
  local count=0

  if [[ ! -d "$src_dir" ]]; then
    echo "Error: Missing $src_dir" >&2
    exit 1
  fi

  if [[ "$DRY_RUN" != true ]]; then
    mkdir -p "$dst_dir"
  fi

  for src in "$src_dir"/*; do
    [[ -d "$src" ]] || continue
    local name
    name="$(basename "$src")"
    # Never touch Codex built-in system skills directory
    if [[ "$name" == ".system" ]]; then
      continue
    fi

    local dst="$dst_dir/$name"
    backup_target "$dst" "skills/$name"

    if [[ "$DRY_RUN" == true ]]; then
      log "[dry-run] copy: $src -> $dst"
    else
      rm -rf "$dst"
      cp -Rp "$src" "$dst"
    fi
    count=$((count + 1))
  done

  log "Installed $count skill(s) -> $dst_dir (preserved .system if present)"
}

check_codex_config() {
  local cfg="$CODEX_HOME/config.toml"
  log ""
  if [[ ! -f "$cfg" ]]; then
    log "Note: $cfg does not exist yet."
    log "After logging into Codex, add the following to $cfg to enable subagents:"
    cat <<'EOF'
  [features]
  multi_agent = true

  [agents]
  max_threads = 15
  max_depth = 1
  job_max_runtime_seconds = 1800
EOF
    return 0
  fi

  local missing=false
  if ! grep -Eq '^[[:space:]]*multi_agent[[:space:]]*=[[:space:]]*true' "$cfg"; then
    missing=true
  fi
  if ! grep -Eq '^[[:space:]]*\[agents\]' "$cfg"; then
    missing=true
  fi

  if [[ "$missing" == true ]]; then
    log "Reminder: Verify $cfg has multi-agent support enabled:"
    cat <<'EOF'
  [features]
  multi_agent = true

  [agents]
  max_threads = 15
  max_depth = 1
  job_max_runtime_seconds = 1800
EOF
  else
    log "Config check: $cfg already has multi_agent and [agents] configured."
  fi
}

log "Source: $SCRIPT_DIR"
log "Target: $CODEX_HOME"
if [[ "$DRY_RUN" == true ]]; then
  log "Mode: dry-run (no files will be modified)"
fi
log ""

case "$ONLY" in
  all)
    install_agents_md
    install_agents
    install_skills
    ;;
  agents-md)
    install_agents_md
    ;;
  agents)
    install_agents
    ;;
  skills)
    install_skills
    ;;
esac

if [[ "$BACKUP_CREATED" == true ]]; then
  log ""
  if [[ "$DRY_RUN" == true ]]; then
    log "Backups would be saved to: $BACKUP_DIR"
  else
    log "Existing files backed up to: $BACKUP_DIR"
  fi
fi

if [[ -d "$HOME/.agents/skills" ]]; then
  log ""
  log "Note: Detected $HOME/.agents/skills on this machine."
  log "All skills are now unified in $CODEX_HOME/skills; remove old duplicates in $HOME/.agents/skills if needed to avoid duplicate skill entries."
fi

check_codex_config
