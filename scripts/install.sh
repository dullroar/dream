#!/usr/bin/env bash
# Install the dream tool and its three skills for the current user (Linux and macOS).
#
# Run me when: I want to install or update dream and the /dream, /dream-now and /dream-kickoff skills for my user.
#
# Usage: install.sh [--no-venv] [--name-prefix PREFIX] [--dry-run]
#   (no option)          make a private virtual environment, install the package in it,
#                        write the launchers and copy the skills
#   --no-venv            do not make a virtual environment; the launchers run python3 -m dream
#                        with PYTHONPATH set to the src directory of this repository
#   --name-prefix PREFIX install the skills with PREFIX before each name
#   --dry-run            print the actions and write nothing
#
# The home directory comes from $HOME. The script copies files. It makes no symbolic link.
# It never replaces a file that it did not install: it reports the conflict and continues.
# Exit code 1 means that a conflict remains. The script makes no cron entry, no systemd unit
# and no scheduled task. It changes no file of a target repository. A second run gives the same files.
set -euo pipefail

MARKER="dream-installer-marker v1 (installed by scripts/install.sh; scripts/uninstall.sh removes it)"
REPO="$(cd "$(dirname "$0")/.." && pwd -P)"

NO_VENV=0
DRY_RUN=0
PREFIX=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-venv) NO_VENV=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --name-prefix)
      [ "$#" -ge 2 ] || { echo "error: --name-prefix needs a value" >&2; exit 2; }
      PREFIX="$2"; shift ;;
    --name-prefix=*) PREFIX="${1#--name-prefix=}" ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "error: unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ -n "$PREFIX" ] && ! [[ "$PREFIX" =~ ^[A-Za-z0-9._-]+$ ]]; then
  echo "error: --name-prefix accepts only letters, digits, '.', '_' and '-'" >&2
  exit 2
fi
if [ -z "${HOME:-}" ]; then
  echo "error: HOME is not set" >&2
  exit 2
fi
case "$REPO" in
  *"'"*) echo "error: the repository path contains a single quote; move the repository" >&2; exit 2 ;;
esac

BIN_DIR="$HOME/.local/bin"
SHARE_DIR="$HOME/.local/share/dream"
VENV_DIR="$SHARE_DIR/venv"
SKILL_ROOTS=("$HOME/.claude/skills" "$HOME/.agents/skills")
SKILLS=(dream dream-now dream-kickoff)
LAUNCHERS=(dream dream-now)
CONFLICTS=0

say() { printf '%s\n' "$*"; }
act() {
  # Print an action. Run it only when this is not a dry run.
  say "$( [ "$DRY_RUN" = 1 ] && echo "would: " || echo "do: " )$*"
  if [ "$DRY_RUN" = 0 ]; then "$@"; fi
}
conflict() {
  CONFLICTS=$((CONFLICTS + 1))
  say "conflict: $1 exists and was not installed by dream; kept it. $2"
}

# True when the path is a regular file (not a link) that has the marker.
has_marker() {
  [ -f "$1" ] && [ ! -L "$1" ] && grep -qF "$MARKER" "$1"
}

# True when the skill folder was installed by this script.
skill_is_ours() {
  [ -d "$1" ] && [ ! -L "$1" ] && has_marker "$1/SKILL.md"
}

write_skill_md() {
  # write_skill_md SOURCE DEST NAME: copy SKILL.md, set the name and add the marker after the front matter.
  awk -v marker="<!-- $MARKER -->" -v name="$3" '
    BEGIN { fm = 0; done = 0 }
    NR == 1 && $0 == "---" { fm = 1; print; next }
    fm == 1 && $0 ~ /^name:/ { print "name: " name; next }
    fm == 1 && $0 == "---" { fm = 2; print; print marker; done = 1; next }
    { print }
    END { if (!done) print marker }
  ' "$1" > "$2"
}

install_skill() {
  local src="$1" dest="$2" name="$3"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    if ! skill_is_ours "$dest"; then
      conflict "$dest" "Use --name-prefix to install the skill with another name."
      return 0
    fi
    act rm -rf "$dest"
  fi
  act mkdir -p "$(dirname "$dest")"
  act cp -R "$src" "$dest"
  say "$( [ "$DRY_RUN" = 1 ] && echo "would: " || echo "do: " )mark $dest/SKILL.md (name: $name)"
  if [ "$DRY_RUN" = 0 ]; then
    write_skill_md "$src/SKILL.md" "$dest/SKILL.md" "$name"
  fi
}

launcher_body() {
  # launcher_body NAME
  printf '#!/bin/sh\n# %s\n' "$MARKER"
  if [ "$NO_VENV" = 1 ]; then
    printf 'PYTHONPATH='"'"'%s/src'"'"'"${PYTHONPATH:+:$PYTHONPATH}"\nexport PYTHONPATH\n' "$REPO"
    if [ "$1" = dream ]; then
      printf 'exec python3 -m dream "$@"\n'
    else
      printf 'exec python3 -c '"'"'import sys; from dream.cli import main_now; sys.exit(main_now())'"'"' "$@"\n'
    fi
  else
    printf 'exec '"'"'%s/bin/%s'"'"' "$@"\n' "$VENV_DIR" "$1"
  fi
}

install_launcher() {
  local name="$1" dest="$BIN_DIR/$1"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    if ! has_marker "$dest"; then
      conflict "$dest" "Remove it or put another dream launcher first in PATH."
      return 0
    fi
  fi
  act mkdir -p "$BIN_DIR"
  say "$( [ "$DRY_RUN" = 1 ] && echo "would: " || echo "do: " )write launcher $dest"
  if [ "$DRY_RUN" = 0 ]; then
    launcher_body "$name" > "$dest.tmp"
    chmod 755 "$dest.tmp"
    mv -f "$dest.tmp" "$dest"
  fi
}

install_venv() {
  # Build from a temporary copy, so that pip writes nothing into this repository.
  act mkdir -p "$SHARE_DIR"
  act python3 -m venv "$VENV_DIR"
  if [ "$DRY_RUN" = 1 ]; then
    say "would: pip install --no-deps $REPO (from a temporary copy)"
    return 0
  fi
  local tmp
  tmp="$(mktemp -d)"
  cp -R "$REPO/pyproject.toml" "$REPO/README.md" "$REPO/LICENSE" "$REPO/src" "$tmp/"
  say "do: pip install --no-deps $REPO (from a temporary copy)"
  if ! "$VENV_DIR/bin/python" -m pip install --quiet --no-deps --upgrade "$tmp"; then
    rm -rf "$tmp"
    echo "error: pip install failed" >&2
    exit 3
  fi
  rm -rf "$tmp"
}

if [ "$NO_VENV" = 0 ]; then
  install_venv
fi
for name in "${LAUNCHERS[@]}"; do
  install_launcher "$name"
done
for root in "${SKILL_ROOTS[@]}"; do
  for name in "${SKILLS[@]}"; do
    install_skill "$REPO/skills/$name" "$root/$PREFIX$name" "$PREFIX$name"
  done
done

case ":${PATH:-}:" in
  *":$BIN_DIR:"*) ;;
  *) say "note: $BIN_DIR is not in PATH. Add it to start dream by name." ;;
esac

if [ "$CONFLICTS" -gt 0 ]; then
  say "result: $CONFLICTS conflict(s) remain. The other files are installed."
  exit 1
fi
if [ "$DRY_RUN" = 1 ]; then
  say "result: dry run, nothing written"
else
  say "result: installed"
fi
