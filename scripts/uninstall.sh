#!/usr/bin/env bash
# Remove the dream launchers, skills and virtual environment that scripts/install.sh installed.
#
# Run me when: I want to remove dream and its skills from my user directories.
#
# Usage: uninstall.sh [--dry-run]
#   --dry-run   print the actions and remove nothing
#
# The home directory comes from $HOME. The script removes only files that have the installer
# marker, and the private virtual environment. It keeps the configuration and the state,
# and prints where they are.
set -euo pipefail

MARKER="dream-installer-marker v1 (installed by scripts/install.sh; scripts/uninstall.sh removes it)"

DRY_RUN=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "error: unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
if [ -z "${HOME:-}" ]; then
  echo "error: HOME is not set" >&2
  exit 2
fi

BIN_DIR="$HOME/.local/bin"
SHARE_DIR="$HOME/.local/share/dream"
VENV_DIR="$SHARE_DIR/venv"
SKILL_ROOTS=("$HOME/.claude/skills" "$HOME/.agents/skills")

act() {
  say_prefix="do: "
  [ "$DRY_RUN" = 1 ] && say_prefix="would: "
  printf '%s%s\n' "$say_prefix" "$*"
  if [ "$DRY_RUN" = 0 ]; then "$@"; fi
}
has_marker() {
  [ -f "$1" ] && [ ! -L "$1" ] && grep -qF "$MARKER" "$1"
}

for name in dream dream-now; do
  if has_marker "$BIN_DIR/$name"; then
    act rm -f "$BIN_DIR/$name"
  elif [ -e "$BIN_DIR/$name" ] || [ -L "$BIN_DIR/$name" ]; then
    echo "kept: $BIN_DIR/$name (not installed by dream)"
  fi
done

for root in "${SKILL_ROOTS[@]}"; do
  [ -d "$root" ] || continue
  for dir in "$root"/*; do
    [ -d "$dir" ] && [ ! -L "$dir" ] || continue
    if has_marker "$dir/SKILL.md"; then
      act rm -rf "$dir"
    fi
  done
done

if [ -d "$VENV_DIR" ] && [ ! -L "$VENV_DIR" ]; then
  act rm -rf "$VENV_DIR"
fi
if [ -d "$SHARE_DIR" ] && [ -z "$(ls -A "$SHARE_DIR")" ]; then
  act rmdir "$SHARE_DIR"
fi

config_dir="${DREAM_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/dream}"
state_dir="${DREAM_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dream}"
echo "kept: configuration in $config_dir"
echo "kept: state in $state_dir"
echo "Remove these two directories yourself if you do not need them."
if [ "$DRY_RUN" = 1 ]; then
  echo "result: dry run, nothing removed"
else
  echo "result: uninstalled"
fi
