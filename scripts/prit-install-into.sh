#!/usr/bin/env bash
# Install the prit skill and its scripts into another repository. Never overwrites a different file.
#
# Run me when: I want to add the /prit skill to an existing repository (do it on a branch in that repository).
#
# Usage: prit-install-into.sh [--update] <path-of-target-repository>
#   --update   overwrite our own prit files in the target when they differ (a newer version of the skill).
#              Without it, a differing file is a conflict and nothing is copied.
# Copies: .agents/skills/prit/SKILL.md, .claude/skills/prit/SKILL.md (a real copy, no symbolic link),
# scripts/prit-*.sh (not the install scripts), docs/prit.md (with a gist line). Creates plans/archive/.gitkeep when absent. Safe to run twice.
# Exit 1 if a target file exists and differs, or the target is not a Git work tree. Nothing is copied then.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
src=$(cd "$here/.." && pwd)

update=0
if [ "${1:-}" = "--update" ]; then update=1; shift; fi
[ "$#" -eq 1 ] || { echo "usage: prit-install-into.sh [--update] <target-repo>" >&2; exit 1; }
dst=$(cd "$1" && pwd) || { echo "prit-install: no such folder: $1" >&2; exit 1; }
git -C "$dst" rev-parse --is-inside-work-tree >/dev/null 2>&1 || { echo "prit-install: not a Git work tree: $dst" >&2; exit 1; }
[ "$dst" != "$src" ] || { echo "prit-install: the target is the source repository" >&2; exit 1; }

files=(.agents/skills/prit/SKILL.md .claude/skills/prit/SKILL.md docs/prit.md)
for f in "$src"/scripts/prit-*.sh; do
  case "$(basename "$f")" in prit-install-*) continue ;; esac   # the installers stay in repo-template
  files+=("scripts/$(basename "$f")")
done

conflicts=0
for f in "${files[@]}"; do
  if [ "$update" -eq 0 ] && [ -e "$dst/$f" ] && ! cmp -s "$src/$f" "$dst/$f"; then
    echo "CONFLICT: $f exists in the target and differs" >&2
    conflicts=1
  fi
done
[ "$conflicts" -eq 0 ] || exit 1

for f in "${files[@]}"; do
  if [ -e "$dst/$f" ] && cmp -s "$src/$f" "$dst/$f"; then
    echo "same:   $f"
  elif [ -e "$dst/$f" ]; then
    cp -p "$src/$f" "$dst/$f"
    echo "updated: $f"
  else
    mkdir -p "$dst/$(dirname "$f")"
    cp -p "$src/$f" "$dst/$f"
    echo "copied: $f"
  fi
done
if [ ! -e "$dst/plans/archive" ]; then
  mkdir -p "$dst/plans/archive"
  touch "$dst/plans/archive/.gitkeep"
  echo "made:   plans/archive/.gitkeep"
fi

cat <<'MSG'
Next, by hand in the target repository:
- If it has AGENTS.md: add to the rule about pushing: 'When the user says "PR it" or runs /prit, that is
  authorization to push the current branch, open a PR, merge it and delete the merged branch. See docs/prit.md.'
- Index files differ between repositories. Add a line for the new files where the repository lists them
  (for example docs/README.md and scripts/README.md), or run its index builder (scripts/build_indexes.py
  or scripts/build_context_indexes.py). Then run the checks of the repository (scripts/check_context.py).
MSG
