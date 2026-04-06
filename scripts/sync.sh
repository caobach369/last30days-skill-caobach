#!/usr/bin/env bash
# sync.sh - Deploy last30days skill to all host locations
# Usage: bash scripts/sync.sh  (run from repo root)
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
echo "Source: $SRC"

sync_file() {
  local src="$1"
  local dest="$2"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a "$src" "$dest"
  else
    cp -f "$src" "$dest"
  fi
}

sync_tree_contents() {
  local src_dir="$1"
  local dest_dir="$2"
  mkdir -p "$dest_dir"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a "$src_dir/" "$dest_dir/"
  else
    cp -R "$src_dir/." "$dest_dir/"
  fi
}

detect_python_cmd() {
  if [ -x "$SRC/venv312/Scripts/python.exe" ]; then
    echo '"$SRC/venv312/Scripts/python.exe"'
  elif command -v python3 >/dev/null 2>&1; then
    echo "python3"
  elif command -v python >/dev/null 2>&1; then
    echo "python"
  elif command -v py >/dev/null 2>&1; then
    echo "py -3"
  else
    echo ""
  fi
}

PYTHON_CMD="$(detect_python_cmd)"

TARGETS=(
  "$HOME/.claude/skills/last30days"
  "$HOME/.agents/skills/last30days"
  "$HOME/.codex/skills/last30days"
)

for t in "${TARGETS[@]}"; do
  echo ""
  echo "--- Syncing to $t ---"
  mkdir -p "$t/scripts/lib"

  sync_file "$SRC/SKILL.md" "$t/"

  # Main script + lib modules
  sync_file "$SRC/scripts/last30days.py" "$t/scripts/"
  for module in "$SRC/scripts/lib/"*.py; do
    sync_file "$module" "$t/scripts/lib/"
  done

  # Vendor directory (bird-search CLI)
  if [ -d "$SRC/scripts/lib/vendor" ]; then
    sync_tree_contents "$SRC/scripts/lib/vendor" "$t/scripts/lib/vendor"
  fi

  # Fixtures
  if [ -d "$SRC/fixtures" ]; then
    sync_tree_contents "$SRC/fixtures" "$t/fixtures"
  fi

  # Count and report
  mod_count=$(ls "$t/scripts/lib/"*.py 2>/dev/null | wc -l | tr -d ' ')
  echo "  Copied $mod_count modules"

  # Verify imports
  if [ -n "$PYTHON_CMD" ]; then
    if (cd "$t/scripts" && eval "$PYTHON_CMD -c \"from lib import youtube_yt, bird_x, render, ui; print('  Import check: OK')\"" 2>&1); then
      true
    else
      echo "  Import check FAILED"
    fi
  else
    echo "  Import check skipped — no Python interpreter found in PATH"
  fi
done

echo ""
echo "Sync complete."
